# os-nebula-commander: Nebula for OPNsense

An OPNsense plugin that runs [Nebula](https://github.com/slackhq/nebula) mesh networks on the
firewall, under **VPN > Nebula Commander**. The firewall can join two kinds of network, side by side:

- **Nebula Commander networks.** Enroll with a one-time code from a
  [Nebula Commander](https://nebulacommander.com/) server. The server issues the certificate and
  the config, and an administrator decides there what this firewall routes. The plugin runs the
  same client (`ncclient`) as Nebula Commander's Windows and Linux apps.
- **Standalone networks.** These are plain Nebula configs with no server. Paste or upload a
  `config.yaml` with its certificates, or fill in a short form.

On either kind, the firewall can be a **subnet router**, giving mesh nodes access to a LAN behind
it, and an **exit node**, sending mesh nodes' internet traffic out of WAN with NAT. The plugin adds
the pf pass and NAT rules for this itself.

Tested on OPNsense 26.7 (FreeBSD 15.1, amd64) with Nebula 1.12.0.

## How it works

### Two firewall layers

| Layer | Decides | Configured in |
|---|---|---|
| Nebula's own firewall | **Who** may reach this firewall or the subnets it routes, and on which ports | Nebula Commander (group rules, route "Used by"), or the `firewall:` section of a standalone config |
| pf (OPNsense) | That forwarded traffic may leave the Nebula interfaces at all | The plugin's automatic rules (Settings > Automatic firewall rules), or your own rules on the **Nebula** interface group |

Nebula filters first. The automatic pf rules only open the path for traffic Nebula has already
admitted. They also check each route again by source, because Nebula admits an exit node's users
to `0.0.0.0/0`, and that includes the LANs behind this firewall:
- a pass to each routed subnet, from a pf table of that route's users. These are Nebula
  Commander's "Used by" members and the subnets they route. A route with no users gets no rule.
- for an exit node, a pass from the exit route's users to anything outside `<nc_not_exit>`
  (private space, the overlays, the routed subnets), plus outbound NAT of the overlay network on
  WAN. A user who should also reach a LAN goes in that route's "Used by" too.
- a standalone config, or a Nebula Commander server up to 0.9.2, sends no user lists. Its routes
  are then limited to the device's own overlay network: other Nebula networks are kept out, but
  exit users of the same network are not.
- table files live in `/var/db/nebula-commander/pf/` and are rewritten on every filter reload;
- a WAN pass for Nebula's UDP port when it is fixed;
- a block from the Nebula group to the firewall's own addresses, such as the GUI and SSH on the LAN
  address. A routed subnet reaches the hosts behind the firewall, not the firewall itself. Your own
  pass rules on the Nebula group run first, so you can still allow access to the firewall.

Switch the automatic rules off to write your own on the Nebula group.

There is no window in which a starting network is open:
- Nebula loads its firewall before it creates the tun device.
- A config with no inbound rules drops all inbound traffic.
- OPNsense loads its default-deny rule before interfaces come up at boot.
- A new Nebula device is blocked by pf until the plugin's rules for it are loaded.

### Routing state, not pf rules

Neither `ncclient` nor the standalone runner touches pf: OPNsense owns the ruleset and rewrites it
on every reload. Instead, each Nebula device gets a small state file in `/var/run/ncclient/routing/`
listing:
- the routed subnets;
- whether it is an exit node;
- its overlay network and listen port.

The plugin's firewall hook turns these files into rules on every filter reload, and a reload runs
whenever a file changes. Devices are named `nc-*` (Nebula Commander) or `nb-*` (standalone), and
every device joins the **Nebula** interface group.

### Standalone networks

`python/ncstandalone` (store, form, runner) runs one Nebula per saved config, under
`rc.d/nebula_standalone`. It has no OPNsense-specific code, so it can later move into
`ncclient` as a "local network" type.

- **Saving a config.** The config is refused unless `nebula -test` accepts the exact file that will
  run. The plugin changes only three things in a pasted config:
  - the certificates and key are stored inline;
  - `tun.dev` is set to `nb-<id>`;
  - a per-network `local_api.control.socket` path is added if the config sets none.
- **The firewall section is never changed.**
- **Routes and exit node.** The routes are the host certificate's unsafe networks
  (`-unsafe-networks` when signing). `0.0.0.0/0` in the certificate makes the firewall an exit node.
- **Files.** Configs live in `/var/db/nebula-commander/standalone/<id>/`, readable by root only.
  The private key never reaches the browser: editing a pasted config reloads it without its `pki`
  section, and certificate fields left empty keep the saved ones.

## Installing

From the package repository at `pkgs.nebulacommander.com`, on the firewall:

```sh
fetch -o /usr/local/etc/pkg/repos/NebulaCommander.conf https://pkgs.nebulacommander.com/opnsense/NebulaCommander.conf
mkdir -p /usr/local/etc/pkg/keys
fetch -o /usr/local/etc/pkg/keys/nebulacommander-opnsense.pub https://pkgs.nebulacommander.com/opnsense/nebulacommander-opnsense.pub
```

Then install **os-nebula-commander** under **System > Firmware > Plugins**. OPNsense only
installs plugins on an up-to-date firewall. To test a package you built yourself, use
`pkg add <file>`.

## Releasing

CI (`.github/workflows/build.yml`) runs the tests and builds the package in a FreeBSD 15 VM on
every push. The VM is set up like an OPNsense 26.7 host by `build/ci/freebsd-prepare.sh`, with
dependencies from OPNsense's own package repository.

To release:
1. Set `PLUGIN_VERSION` in `net/nebula-commander/Makefile`, and in `build/ncclient.ref` the
   service tag or full commit SHA to bundle. It must exist in the service repo.
2. Push the tag `vX.Y.Z`. CI attaches the package and `SHA256SUMS.txt` to a **draft** release.
3. Write the release notes and publish the release. `publish.yml` then asks the package site to
   rebuild. The site signs its OPNsense repository from the published releases; see
   `packaging/opnsense/README.md` in nebula-commander-distribution.

## Using it

1. Install the plugin (see Installing above), then on the **Settings** tab enable it and press
   Apply.
2. **Nebula Commander network:**
   1. In Nebula Commander, create a node for the firewall and generate an enrollment code.
   2. On the **Networks** tab, enter the server URL and the code.
   3. The firewall reports its interfaces and subnets. In Nebula Commander, advertise the subnets
      and/or the exit node for this node and pick who uses them ("Used by"). The certificate is
      re-signed, and the **Routes** tab shows what was applied.
   4. Routes other routers offer to this firewall (site to site) are accepted on the **Routes**
      tab.
3. **Standalone network:** on the **Networks** tab, under *Standalone Nebula networks*, give it a
   name, then either:
   - paste or upload a `config.yaml`. If its `pki` entries are file paths, add the CA, host
     certificate and key in the fields below it.
   - or choose *Filling in a form*: lighthouses, listen port, routes through other nodes and inbound
     rules. For traffic to a subnet behind this firewall, set "To subnet" (Nebula 1.10+ needs
     `local_cidr` for forwarded traffic).
4. Logs: **VPN > Nebula Commander > Log File** (`/var/log/nebulacommander/`).

## Building

The package is built on FreeBSD/OPNsense amd64 (`pkg create` needs it):

```sh
build/build-pkg.sh --ncclient <path to nebula-commander-service/ncclient> --out <dir>
```

The script:
- fetches the pinned `opnsense/plugins` build framework and the pinned upstream Nebula release,
  checking the Nebula release's SHA-256;
- bundles `ncclient` and `ncstandalone`;
- lints the PHP and Python;
- runs `make package`.

FreeBSD's own `security/nebula` port is too old for Nebula's v2 certificates, which is why the
upstream release is bundled. Every packaged file gets the build time as its mtime. This matters
because OPNsense only recompiles a page template that is newer than its cached copy.

On the testbed, `build/build-in-testbed.sh [<service-repo rev>]` builds in the OPNsense guest from
a `git archive` of the service repo and copies the package to `build/out/`.

## Tests

- **`python/tests`** cover the standalone store, form and runner. They use the real `nebula` and
  `nebula-cert`, and skip when those are missing:
  `python -m pytest python/tests`
- **`tests/e2e/`** checks routing, NAT and both network kinds on the
  [testbed](../testbed). It needs the `opnsense` and `lan-host` guests and the Nebula Commander dev
  server.
  1. Build the ncclient image (`nc-e2e-ncclient:local`) from nebula-commander-service.
  2. Run `tests/e2e/standalone-pki.sh`. It writes a plain Nebula CA, configs and keys to
     `tests/e2e/.standalone/`, which is gitignored.
  3. One-time setup:
     - enroll OPNsense and the two containers in the dev server;
     - advertise `192.168.56.0/24` and the exit node with the peer as consumer;
     - add `.standalone/opnsense/` as a standalone config.
  4. Run `tests/e2e/run.sh up`, then `tests/e2e/run.sh check`. It prints pass or fail per check:
     - mesh → LAN, routed and not NAT'd;
     - LAN → mesh;
     - exit-node NAT;
     - the standalone network and its firewall;
     - the log target.
  5. Optionally, `NC_TOKEN_FILE=<file with an NC API token> tests/e2e/run.sh exit-only`. It
     makes the peer an exit-only user and checks that it reaches the internet but not the LAN.
     Then it restores both routes.

## Known limits

- **No per-port control of a routed subnet in Nebula Commander yet.** A route's "Used by"
  consumers may reach the whole subnet on any port; group rules only cover the firewall's own
  overlay IP. Standalone configs can scope ports with `local_cidr` rules.
- An exit node doesn't forward to private addresses upstream (an ISP router on `192.168.0.1`, a
  corporate network). Advertise such a network as a route to reach it.
- Changes to a route's "Used by" list (or to a group in it) reach pf on the next poll, about a
  minute.
- No DNS integration (Unbound) and no overlapping-subnet remapping.
- The firewall does not use another node as its own exit node.
- On plain FreeBSD (without OPNsense) only IP forwarding is set up, and NAT is left to you.
- After a reboot, a Nebula Commander network's rules return with its first poll, about a minute. Its
  traffic is blocked until then.

## Layout

```
net/nebula-commander/          the plugin, laid out like opnsense/plugins
  src/etc/inc/plugins.inc.d/   services, syslog, interface group, devices, firewall hook
  src/etc/rc.d/                nebula_commander (ncclient), nebula_standalone
  src/opnsense/mvc/            model, API controllers, the page
  src/opnsense/scripts/        ncctl.py: configd backend for the API
  src/opnsense/service/        configd actions, rc.conf.d and syslog templates
python/ncstandalone/           the standalone runner (portable)
build/                         package build scripts
tests/e2e/                     testbed end-to-end harness
```

## License

GPL-3.0-or-later, see [LICENSE](LICENSE).
