<?php

/*
 * Nebula Commander OPNsense plugin (os-nebula-commander)
 *
 * This program is free software: you can redistribute it and/or modify it under the
 * terms of the GNU General Public License as published by the Free Software Foundation,
 * either version 3 of the License, or (at your option) any later version.
 * See the LICENSE file at the top of the repository.
 */

/*
 * How routing works: ncclient (the Nebula Commander client) never touches pf, and neither does
 * the standalone runner (ncstandalone, plain Nebula configs added on the Networks tab; it
 * publishes the routes in its host certificate the same way). Every poll they write
 * one JSON file per Nebula device to NEBULACOMMANDER_STATE_DIR (the subnets the
 * Nebula Commander administrator advertised for this firewall, whether it is an exit node,
 * Nebula's listen port, the overlay networks) and runs `configctl filter reload` when that
 * changes. The filter reload calls nebulacommander_firewall() below, which turns the files
 * into pass and outbound NAT rules.
 *
 * Nebula's own firewall (the rules in Nebula Commander) decides who gets in, but it admits an
 * exit node's users to 0.0.0.0/0, which also covers every LAN behind this firewall. So pf
 * scopes each route again by source: a pf table per device and route holds the route's
 * users ("sources" in the state file, from Nebula Commander's "Used by"), and the exit rule
 * only passes to destinations outside private space and the routed subnets. A state without
 * sources (a standalone config, or a Nebula Commander server up to 0.9.2) is scoped to the
 * device's own overlay network.
 */

const NEBULACOMMANDER_STATE_DIR = '/var/run/ncclient/routing';
const NEBULACOMMANDER_IFGROUP = 'nebula';
const NEBULACOMMANDER_EXIT_ROUTES = ['0.0.0.0/0', '::/0'];
/* pf table files, rewritten on every filter reload. */
const NEBULACOMMANDER_TABLE_DIR = '/var/db/nebula-commander/pf';
/* Destinations an exit node never forwards to (same list as ncclient's route_scope). */
const NEBULACOMMANDER_NOT_EXIT = [
    '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8', '169.254.0.0/16',
    '172.16.0.0/12', '192.168.0.0/16', '224.0.0.0/4', '240.0.0.0/4',
    '::1/128', 'fc00::/7', 'fe80::/10', 'ff00::/8',
];

function nebulacommander_settings()
{
    return (new \OPNsense\NebulaCommander\General());
}

function nebulacommander_enabled()
{
    return !nebulacommander_settings()->enabled->isEmpty();
}

/**
 * The state files ncclient published, one per Nebula device, newest data only:
 * a file whose device no longer exists is ignored.
 * @return array of decoded states
 */
function nebulacommander_states()
{
    $states = [];
    foreach (glob(NEBULACOMMANDER_STATE_DIR . '/*.json') ?: [] as $path) {
        $state = json_decode(@file_get_contents($path), true);
        if (!is_array($state) || empty($state['tun_dev']) || empty($state['device_present'])) {
            continue;
        }
        if (!preg_match('/^[a-zA-Z0-9_.-]{1,15}$/', $state['tun_dev'])) {
            continue;
        }
        $states[] = $state;
    }
    return $states;
}

/**
 * "10.88.0.2/24" -> "10.88.0.0/24"; null for anything that is not an IPv4/IPv6 CIDR.
 */
function nebulacommander_network($cidr)
{
    if (!is_string($cidr) || strpos($cidr, '/') === false) {
        return null;
    }
    list($addr, $bits) = explode('/', $cidr, 2);
    if (!ctype_digit($bits)) {
        return null;
    }
    $packed = @inet_pton($addr);
    if ($packed === false) {
        return null;
    }
    $bits = (int)$bits;
    $len = strlen($packed) * 8;
    if ($bits > $len) {
        return null;
    }
    $out = '';
    for ($i = 0; $i < strlen($packed); $i++) {
        $keep = max(0, min(8, $bits - $i * 8));
        $mask = $keep == 0 ? 0 : (0xff << (8 - $keep)) & 0xff;
        $out .= chr(ord($packed[$i]) & $mask);
    }
    return inet_ntop($out) . '/' . $bits;
}

function nebulacommander_is_inet6($cidr)
{
    return strpos($cidr, ':') !== false;
}

/**
 * Who may use $route through this device, as clean CIDRs. With "sources" in the state, the
 * route's entry ([] = no one); without, the device's own overlay network.
 */
function nebulacommander_route_sources($state, $route)
{
    if (isset($state['sources']) && is_array($state['sources'])) {
        $raw = $state['sources'][$route] ?? [];
    } else {
        $raw = $state['overlay_networks'] ?? [];
    }
    $nets = [];
    foreach (is_array($raw) ? $raw : [] as $cidr) {
        $net = nebulacommander_network($cidr);
        if ($net !== null && !in_array($net, NEBULACOMMANDER_EXIT_ROUTES) && !in_array($net, $nets)) {
            $nets[] = $net;
        }
    }
    return $nets;
}

/**
 * Write a pf table file (atomically) and register the table; returns "<name>" for a rule.
 */
function nebulacommander_table(\OPNsense\Firewall\Plugin $fw, $name, $nets, &$written)
{
    if (!is_dir(NEBULACOMMANDER_TABLE_DIR)) {
        @mkdir(NEBULACOMMANDER_TABLE_DIR, 0755, true);
    }
    $path = NEBULACOMMANDER_TABLE_DIR . "/{$name}.txt";
    $tmp = "{$path}.tmp";
    @file_put_contents($tmp, implode("\n", $nets) . "\n");
    @chmod($tmp, 0644);
    @rename($tmp, $path);
    $written[] = $path;
    $fw->registerTable($name, false, $path);
    return "<{$name}>";
}

function nebulacommander_table_name($dev, $route)
{
    /* pf table names are at most 31 characters */
    return 'nc_' . substr(md5("{$dev}|{$route}"), 0, 16);
}

function nebulacommander_services()
{
    $services = [];

    if (!nebulacommander_enabled()) {
        return $services;
    }

    $services[] = [
        'description' => gettext('Nebula Commander'),
        'pidfile' => '/var/run/nebula_commander.pid',
        'configd' => [
            'restart' => ['nebulacommander nc_restart'],
            'start' => ['nebulacommander nc_start'],
            'stop' => ['nebulacommander nc_stop'],
        ],
        'name' => 'nebulacommander',
    ];

    $services[] = [
        'description' => gettext('Nebula (standalone configs)'),
        'pidfile' => '/var/run/nebula_standalone.pid',
        'configd' => [
            'restart' => ['nebulacommander standalone_restart'],
            'start' => ['nebulacommander standalone_start'],
            'stop' => ['nebulacommander standalone_stop'],
        ],
        'name' => 'nebulastandalone',
    ];

    return $services;
}

function nebulacommander_syslog()
{
    return [
        'nebulacommander' => ['facility' => ['nebula-commander']],
    ];
}

/**
 * The "Nebula" interface group: every Nebula device ncclient starts joins it (ncclient runs
 * `ifconfig <dev> group nebula`), so rules on this group follow the devices across
 * networks and restarts without assigning interfaces.
 */
function nebulacommander_interfaces()
{
    $interfaces = [];

    if (!nebulacommander_enabled()) {
        return $interfaces;
    }

    $interfaces[NEBULACOMMANDER_IFGROUP] = [
        'descr' => gettext('Nebula (Group)'),
        'if' => NEBULACOMMANDER_IFGROUP,
        'virtual' => true,
        'enable' => true,
        'type' => 'group',
        'networks' => [],
    ];

    return $interfaces;
}

/**
 * Lets a Nebula device be assigned as an interface (Interfaces > Assignments) by those who
 * want per-network rules. Not needed for the automatic rules, which use the group.
 */
function nebulacommander_devices()
{
    $names = [];
    foreach (nebulacommander_states() as $state) {
        $names[$state['tun_dev']] = [
            'descr' => sprintf('%s (Nebula)', $state['tun_dev']),
            'ifdescr' => 'Nebula',
            'name' => $state['tun_dev'],
        ];
    }

    return [[
        'configurable' => false,
        'pattern' => '^(nc|nb)-',   /* ncclient's nc-*, the standalone runner's nb-* */
        'spoofmac' => false,
        'type' => 'nebula',
        'typedescr' => gettext('Nebula'),
        'volatile' => true,
        'names' => $names,
    ]];
}

function nebulacommander_firewall(\OPNsense\Firewall\Plugin $fw)
{
    global $config;

    if (!nebulacommander_enabled()) {
        return;
    }
    $mdl = nebulacommander_settings();
    if ($mdl->autoRules->isEmpty()) {
        return;
    }

    $mapping = iterator_to_array($fw->getInterfaceMapping());
    /* Same logging switches the core's own automatic rules use. */
    $log = !isset($config['syslog']['nologdefaultpass']);
    $log_nat = !empty($config['syslog']['logoutboundnat']);
    $have_wan = !empty($mapping['wan']);
    $have_group = !empty($mapping[NEBULACOMMANDER_IFGROUP]);

    $base = [
        '#ref' => 'ui/nebulacommander',
        'log' => $log,
        'statetype' => 'keep',
        'type' => 'pass',
    ];

    /* The firewall's own addresses are never reachable through the automatic rules. Its LAN
     * address sits inside the LAN it routes, so the route pass below would otherwise open
     * its SSH and GUI to every node allowed to use that route. These rules run after the
     * admin's own (floating, group and interface rules come first), so a rule on the Nebula
     * group can still allow access to the firewall on purpose. */
    $states = nebulacommander_states();
    if ($have_group && !empty($states)) {
        foreach (['inet', 'inet6'] as $inet) {
            $fw->registerFilterRule(
                500000,
                [
                    'interface' => NEBULACOMMANDER_IFGROUP,
                    'direction' => 'in',
                    'ipprotocol' => $inet,
                    'to' => '(self)',
                    'type' => 'block',
                    'quick' => true,
                    'descr' => 'Nebula Commander: no access to this firewall over Nebula',
                ],
                $base
            );
        }
    }

    $ports_opened = [];
    $written = [];
    /* Exit traffic never goes to private space, any overlay or any routed subnet: those are
     * reached through routes, by the route's own users. */
    $not_exit = NEBULACOMMANDER_NOT_EXIT;
    foreach ($states as $state) {
        foreach (array_merge($state['overlay_networks'] ?? [], $state['routes'] ?? []) as $cidr) {
            $net = nebulacommander_network($cidr);
            if ($net !== null && !in_array($net, NEBULACOMMANDER_EXIT_ROUTES) && !in_array($net, $not_exit)) {
                $not_exit[] = $net;
            }
        }
    }
    $not_exit_table = null;
    foreach ($states as $state) {
        $dev = $state['tun_dev'];

        /* Nebula's own UDP port on WAN: lets peers reach this firewall directly. A random
         * port (0) needs no rule: hole punching from the outbound side covers it. */
        $port = isset($state['listen_port']) ? (int)$state['listen_port'] : 0;
        if ($have_wan && $port > 0 && $port <= 65535 && !in_array($port, $ports_opened)) {
            $ports_opened[] = $port;
            $fw->registerFilterRule(
                500000,
                [
                    'interface' => 'wan',
                    'direction' => 'in',
                    'ipprotocol' => 'inet46',
                    'protocol' => 'udp',
                    'to' => '(self)',
                    'to_port' => $port,
                    'descr' => "Nebula Commander: Nebula UDP {$port}",
                ],
                $base
            );
        }

        if (!$have_group) {
            continue;
        }

        /* Subnet router: forward to each advertised subnet, from that route's users only. A
         * route nobody uses gets no rule. The rules sit on the Nebula group (pf can't name a
         * device that isn't assigned); Nebula only accepts a packet on a device from a peer
         * whose certificate holds the source, so one network's sources don't arrive on
         * another's device. */
        foreach ($state['routes'] ?? [] as $route) {
            $net = nebulacommander_network($route);
            if ($net === null || in_array($net, NEBULACOMMANDER_EXIT_ROUTES)) {
                continue;
            }
            $sources = nebulacommander_route_sources($state, $net);
            if (empty($sources)) {
                continue;
            }
            $fw->registerFilterRule(
                500000,
                [
                    'interface' => NEBULACOMMANDER_IFGROUP,
                    'direction' => 'in',
                    'ipprotocol' => nebulacommander_is_inet6($net) ? 'inet6' : 'inet',
                    'from' => nebulacommander_table($fw, nebulacommander_table_name($dev, $net), $sources, $written),
                    'to' => $net,
                    'descr' => "Nebula Commander: route {$net} ({$dev})",
                ],
                $base
            );
        }

        /* Exit node: from the exit route's users to the internet only, NAT'd out of WAN. The
         * firewall itself stays closed (the block rule above comes first). */
        $exit_routes = $state['exit_routes'] ?? [];
        if (!empty($state['exit_node']) && !empty($exit_routes)) {
            foreach ($exit_routes as $exit) {
                if (!in_array($exit, NEBULACOMMANDER_EXIT_ROUTES)) {
                    continue;
                }
                $inet = nebulacommander_is_inet6($exit) ? 'inet6' : 'inet';
                $sources = nebulacommander_route_sources($state, $exit);
                if (empty($sources)) {
                    continue;
                }
                if ($not_exit_table === null) {
                    $not_exit_table = nebulacommander_table($fw, 'nc_not_exit', $not_exit, $written);
                }
                $fw->registerFilterRule(
                    500000,
                    [
                        'interface' => NEBULACOMMANDER_IFGROUP,
                        'direction' => 'in',
                        'ipprotocol' => $inet,
                        'from' => nebulacommander_table($fw, nebulacommander_table_name($dev, $exit), $sources, $written),
                        'to' => $not_exit_table,
                        'to_not' => true,
                        'descr' => "Nebula Commander: exit node ({$dev})",
                    ],
                    $base
                );
            }
            if ($have_wan && in_array('0.0.0.0/0', $exit_routes)) {
                foreach ($state['overlay_networks'] ?? [] as $overlay) {
                    $net = nebulacommander_network($overlay);
                    if ($net === null || nebulacommander_is_inet6($net)) {
                        continue;
                    }
                    $fw->registerSNatRule(200, [
                        'descr' => "Nebula Commander: exit node NAT {$net} ({$dev})",
                        'interface' => 'wan',
                        'ipprotocol' => 'inet',
                        'source' => ['network' => $net],
                        'destination' => ['any' => true],
                        'log' => $log_nat,
                    ]);
                }
            }
        }
    }

    foreach (glob(NEBULACOMMANDER_TABLE_DIR . '/*.txt') ?: [] as $path) {
        if (!in_array($path, $written)) {
            @unlink($path);
        }
    }
}
