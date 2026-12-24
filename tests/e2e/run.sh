#!/bin/sh
# End-to-end checks for the plugin on the testbed (see README.md, "End-to-end test").
#
#   tests/e2e/run.sh up       start the containers (NC lighthouse + peer, the plain-Nebula
#                             lighthouse + peer) and the helper sidecars
#   tests/e2e/run.sh check    run every check against the running setup; exit 1 if any fails
#   tests/e2e/run.sh down     stop the containers (volumes are kept)
#   tests/e2e/run.sh exit-only  make the NC peer an exit-node-only consumer (through the NC
#                             API), check it reaches the internet but not the LAN, restore
#
# Assumes the one-time setup in README.md is done: testbed guests `opnsense` and `lan-host`
# running, the plugin installed and enabled, OPNsense enrolled in the NC dev server's network
# and advertising 192.168.56.0/24 plus the exit node with the NC peer as consumer, and the
# standalone config from standalone-pki.sh added on the Networks tab.
#
# Environment (defaults match the testbed):
#   TESTBED_DIR    ../../../testbed      the testbed checkout (its .state/ has the SSH key)
#   OPN_SSH_PORT   2226                  OPNsense guest SSH
#   LAN_SSH_PORT   2227                  lan-host guest SSH
#   NC_SERVER      http://172.18.0.1:8081
#   LAN_HOST_IP    192.168.56.181        lan-host's address on OPNsense's LAN
#   LAN_GW_IP      192.168.56.1          OPNsense's own LAN address
#   NC_PEER_IP     10.88.0.3             the NC peer's overlay IP
#   SA_PEER_IP     10.99.0.3             the plain-Nebula peer's overlay IP
#   SA_SSH_EXPECT  open|closed           whether the standalone config lets the peer reach
#                                        lan-host:22 (default: closed)
#   NC_TOKEN_FILE  (none)                exit-only: a file holding an NC admin API token
#   NC_GATEWAY_NODE 2 / NC_PEER_NODE 3   exit-only: the OPNsense and peer node ids in NC
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
TESTBED_DIR=${TESTBED_DIR:-$(cd "$HERE/../../.." && pwd)/testbed}
OPN_SSH_PORT=${OPN_SSH_PORT:-2226}
LAN_SSH_PORT=${LAN_SSH_PORT:-2227}
export NC_SERVER=${NC_SERVER:-http://172.18.0.1:8081}
LAN_HOST_IP=${LAN_HOST_IP:-192.168.56.181}
NC_PEER_IP=${NC_PEER_IP:-10.88.0.3}
SA_PEER_IP=${SA_PEER_IP:-10.99.0.3}
SA_SSH_EXPECT=${SA_SSH_EXPECT:-closed}
KEY=$TESTBED_DIR/.state/id_testbed
COMPOSE="docker compose -p nc-e2e -f $HERE/docker-compose.yml --profile standalone"
SSH_OPTS="-i $KEY -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o BatchMode=yes -o LogLevel=ERROR -o ConnectTimeout=10"

lan_user() {
	sed -n 's/^TESTBED_USER=//p' "$TESTBED_DIR/.state/creds.env" 2>/dev/null | tr -d '"' | head -1
}
opn() { ssh $SSH_OPTS -p "$OPN_SSH_PORT" root@localhost "$@"; }
lan() { ssh $SSH_OPTS -p "$LAN_SSH_PORT" "$(lan_user)@localhost" "$@"; }

die() { echo "run.sh: $*" >&2; exit 2; }

PASS=0
FAIL=0
check() {   # check "<name>" <command...>: pass if the command succeeds
	name=$1
	shift
	if out=$("$@" 2>&1); then
		PASS=$((PASS + 1))
		printf 'PASS  %s\n' "$name"
	else
		FAIL=$((FAIL + 1))
		printf 'FAIL  %s\n' "$name"
		[ -n "$out" ] && printf '%s\n' "$out" | sed -n '1,5s/^/      /p'
	fi
}

# --- the checks --------------------------------------------------------------------------

c_services() { opn 'service nebula_commander status && service nebula_standalone status'; }
c_group() {
	opn 'g=$(ifconfig -g nebula); echo "$g" | grep -q "^nc-" && echo "$g" | grep -q "^nb-" || { echo "nebula group: $g"; exit 1; }'
}
# The route and exit rules are scoped by source: a pf table per device and route.
pf_tables_for() {   # tables of the "on nebula" pass rules whose destination matches $1
	opn "pfctl -sr | grep 'pass in .* on nebula inet from <nc_' | grep -F -- '$1' | sed -n 's/.*from <\\(nc_[0-9a-f]*\\)>.*/\\1/p'"
}
table_has() { opn "pfctl -t $1 -T test $2" >/dev/null 2>&1; }
c_pf_route() {
	for t in $(pf_tables_for "to 192.168.56.0/24"); do table_has "$t" "$NC_PEER_IP" && return 0; done
	echo "no route rule whose table holds $NC_PEER_IP"; return 1
}
c_pf_exit() {
	for t in $(pf_tables_for "to ! <nc_not_exit>"); do
		table_has "$t" "$NC_PEER_IP" && opn 'pfctl -sn | grep -q "nat on .* from 10.88.0.0/24"' && return 0
	done
	echo "no exit rule whose table holds $NC_PEER_IP, or no NAT"; return 1
}
c_mesh_to_lan() { docker exec nc-e2e-peer-web wget -q -T 8 -O - "http://$LAN_HOST_IP/" | grep -q "nginx"; }
c_mesh_to_lan_routed() {
	# lan-host must see the peer's overlay IP (routed, not NAT'd).
	lan "sudo timeout 15 tcpdump -nni any -c 1 'tcp port 80 and src host $NC_PEER_IP' >/dev/null 2>&1" &
	pid=$!
	sleep 3
	docker exec nc-e2e-peer-web wget -q -T 8 -O /dev/null "http://$LAN_HOST_IP/" >/dev/null 2>&1
	wait $pid
}
c_firewall_closed() {
	# The router's own LAN address is inside the routed LAN, but not reachable over Nebula.
	banner=$(docker exec nc-e2e-peer-web sh -c "echo | nc -w 5 ${LAN_GW_IP:-192.168.56.1} 22" 2>/dev/null | head -c 7)
	[ -z "$banner" ] || { echo "got an SSH banner from the firewall: $banner"; return 1; }
}
c_lan_to_mesh() { lan "curl -s --max-time 8 http://$NC_PEER_IP:8080/" | grep -q "peer-ok"; }
c_exit_node() {
	wan=$(opn 'ifconfig vtnet0 inet | sed -n "s/.*inet \([0-9.]*\).*/\1/p" | head -1')
	opn "timeout 20 tcpdump -nni vtnet0 -c 1 'tcp port 80 and src host $wan and dst host 1.1.1.1' >/dev/null 2>&1" &
	pid=$!
	sleep 3
	docker exec nc-e2e-peer-web wget -q -T 8 -O /dev/null http://1.1.1.1/ >/dev/null 2>&1
	wait $pid
}
c_sa_running() { opn 'configctl nebulacommander standalone_list' | grep -q '"state": "running"'; }
c_sa_http() { docker exec nc-e2e-sa-tools wget -q -T 8 -O - "http://$LAN_HOST_IP/" | grep -q "nginx"; }
c_sa_ssh() {
	banner=$(docker exec nc-e2e-sa-tools sh -c "echo | nc -w 6 $LAN_HOST_IP 22" 2>/dev/null | head -c 7)
	if [ "$SA_SSH_EXPECT" = open ]; then [ "$banner" = "SSH-2.0" ]; else [ -z "$banner" ]; fi
}
c_log() { opn 'ls /var/log/nebulacommander/nebulacommander_*.log >/dev/null && grep -q f_local_nebulacommander /usr/local/etc/syslog-ng.conf.d/syslog-ng-local.conf'; }

cmd_up() {
	[ -d "$HERE/.standalone" ] || "$HERE/standalone-pki.sh" >/dev/null || die "standalone-pki.sh failed"
	$COMPOSE up -d || die "docker compose up failed"
	# Sidecars in the peers' network namespaces (the ncclient image has no web server or
	# wget): a web server on the NC peer for LAN -> mesh, and tools on both peers.
	docker rm -f nc-e2e-peer-web nc-e2e-sa-tools >/dev/null 2>&1
	docker run -d --rm --name nc-e2e-peer-web --network container:nc-e2e-peer-1 busybox \
	    sh -c 'mkdir -p /w && echo peer-ok > /w/index.html && exec httpd -f -p 8080 -h /w' >/dev/null
	docker run -d --rm --name nc-e2e-sa-tools --network container:nc-e2e-sa-peer-1 busybox sleep infinity >/dev/null
	echo "up"
}

cmd_check() {
	[ -f "$KEY" ] || die "no testbed SSH key at $KEY (set TESTBED_DIR)"
	opn true || die "cannot reach the OPNsense guest on port $OPN_SSH_PORT"
	lan true || die "cannot reach lan-host on port $LAN_SSH_PORT"
	for c in nc-e2e-peer-web nc-e2e-sa-tools; do
		docker inspect "$c" >/dev/null 2>&1 || die "$c is not running: run.sh up"
	done
	check "services running (Nebula Commander, standalone)" c_services
	check "Nebula devices in the nebula interface group" c_group
	check "pf pass rule for the advertised LAN" c_pf_route
	check "pf exit-node pass rule and outbound NAT" c_pf_exit
	check "NC peer -> LAN host (HTTP)" c_mesh_to_lan
	check "NC peer -> LAN host is routed (LAN host sees overlay IP)" c_mesh_to_lan_routed
	check "the firewall itself is not reachable over the route" c_firewall_closed
	check "LAN host -> NC peer (HTTP over the router)" c_lan_to_mesh
	check "exit node: peer traffic leaves WAN NAT'd" c_exit_node
	check "standalone network running" c_sa_running
	check "standalone peer -> LAN host (HTTP)" c_sa_http
	check "standalone peer -> LAN host:22 is $SA_SSH_EXPECT (its Nebula firewall)" c_sa_ssh
	check "plugin log file (syslog target)" c_log
	echo "$PASS passed, $FAIL failed"
	[ "$FAIL" -eq 0 ]
}

nc_routes() {   # nc_routes <LAN consumers JSON list> <exit consumers JSON list>
	curl -sf -X PATCH -H "Authorization: Bearer $(cat "$NC_TOKEN_FILE")" -H 'Content-Type: application/json' \
	    "$NC_SERVER/api/nodes/${NC_GATEWAY_NODE:-2}" -d "{\"unsafe_routes\": [
	      {\"route\":\"192.168.56.0/24\",\"source\":\"interface\",\"interface\":\"vtnet1\",\"consumers\":$1,\"consumer_groups\":[]},
	      {\"route\":\"0.0.0.0/0\",\"source\":\"exit_v4\",\"consumers\":$2,\"consumer_groups\":[]}]}" >/dev/null
}
c_no_lan_route_rule() { [ -z "$(pf_tables_for 'to 192.168.56.0/24' | while read t; do table_has "$t" "$NC_PEER_IP" && echo "$t"; done)" ]; }
c_mesh_to_lan_blocked() { ! docker exec nc-e2e-peer-web wget -q -T 6 -O /dev/null "http://$LAN_HOST_IP/" 2>/dev/null; }
# A raw HTTP request: 1.1.1.1 redirects to HTTPS, which busybox wget can't follow.
c_internet_via_exit() { docker exec nc-e2e-peer-web sh -c "printf 'HEAD / HTTP/1.0\\r\\nHost: 1.1.1.1\\r\\n\\r\\n' | nc -w 8 1.1.1.1 80" | grep -q "^HTTP/"; }

cmd_exit_only() {
	[ -n "${NC_TOKEN_FILE:-}" ] && [ -f "$NC_TOKEN_FILE" ] || die "set NC_TOKEN_FILE to a file holding an NC API token"
	peer=${NC_PEER_NODE:-3}
	nc_routes "[]" "[$peer]" || die "could not change the routes in NC"
	# Nebula's consumer rules change with the peer's and the firewall's next polls.
	opn 'configctl nebulacommander poll >/dev/null'
	sleep 75
	check "exit-only peer: no route rule for it" c_no_lan_route_rule
	check "exit-only peer: pf exit rule still holds it" c_pf_exit
	check "exit-only peer -> LAN host is blocked" c_mesh_to_lan_blocked
	check "exit-only peer -> internet still works" c_internet_via_exit
	nc_routes "[$peer]" "[$peer]" || echo "run.sh: restoring the routes in NC failed" >&2
	opn 'configctl nebulacommander poll >/dev/null'
	echo "$PASS passed, $FAIL failed (routes restored; allow a minute before run.sh check)"
	[ "$FAIL" -eq 0 ]
}

cmd_down() {
	docker rm -f nc-e2e-peer-web nc-e2e-sa-tools >/dev/null 2>&1
	$COMPOSE stop
}

case "${1:-}" in
	up) cmd_up ;;
	check) cmd_check ;;
	down) cmd_down ;;
	exit-only) cmd_exit_only ;;
	*) echo "usage: $0 up|check|down|exit-only" >&2; exit 2 ;;
esac
