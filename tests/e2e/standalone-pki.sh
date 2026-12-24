#!/bin/sh
# A plain Nebula network (no Nebula Commander) for the standalone-config test:
#   10.99.0.1  sa-lighthouse   container, public at <host>:${SA_LIGHTHOUSE_UDP_PORT:-4244}
#   10.99.0.2  opnsense        the plugin, added as a standalone config; routes 192.168.56.0/24
#   10.99.0.3  sa-peer         container, group "admins", uses 192.168.56.0/24 via 10.99.0.2
# Writes tests/e2e/.standalone/ (gitignored: it holds private keys). Needs nebula-cert.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=$HERE/.standalone
HOST_ADDR=${SA_HOST_ADDR:-172.18.0.1}
PORT=${SA_LIGHTHOUSE_UDP_PORT:-4244}
rm -rf "$OUT"
mkdir -p "$OUT/lighthouse" "$OUT/peer" "$OUT/opnsense"
chmod 700 "$OUT"
cd "$OUT"
nebula-cert ca -name "standalone-test" -out-crt ca.crt -out-key ca.key
nebula-cert sign -name sa-lighthouse -networks 10.99.0.1/24 -ca-crt ca.crt -ca-key ca.key \
    -out-crt lighthouse/host.crt -out-key lighthouse/host.key
nebula-cert sign -name opnsense -networks 10.99.0.2/24 -unsafe-networks 192.168.56.0/24 -groups routers \
    -ca-crt ca.crt -ca-key ca.key -out-crt opnsense/host.crt -out-key opnsense/host.key
nebula-cert sign -name sa-peer -networks 10.99.0.3/24 -groups admins -ca-crt ca.crt -ca-key ca.key \
    -out-crt peer/host.crt -out-key peer/host.key
cp ca.crt lighthouse/ && cp ca.crt peer/ && cp ca.crt opnsense/

cat > lighthouse/config.yaml <<YAML
pki: {ca: /etc/nebula/ca.crt, cert: /etc/nebula/host.crt, key: /etc/nebula/host.key}
lighthouse: {am_lighthouse: true}
listen: {host: 0.0.0.0, port: 4242}
tun: {dev: sa0}
logging: {level: info}
firewall:
  outbound: [{port: any, proto: any, host: any}]
  inbound: [{port: any, proto: icmp, host: any}]
YAML

cat > peer/config.yaml <<YAML
pki: {ca: /etc/nebula/ca.crt, cert: /etc/nebula/host.crt, key: /etc/nebula/host.key}
static_host_map: {"10.99.0.1": ["$HOST_ADDR:$PORT"]}
lighthouse: {hosts: ["10.99.0.1"]}
punchy: {punch: true}
listen: {host: 0.0.0.0, port: 0}
tun:
  dev: sa0
  unsafe_routes: [{route: 192.168.56.0/24, via: 10.99.0.2}]
logging: {level: info}
firewall:
  outbound: [{port: any, proto: any, host: any}]
  inbound:
    - {port: any, proto: icmp, host: any}
    - {port: any, proto: any, host: any, local_cidr: 0.0.0.0/0}
YAML

# What the admin pastes into the plugin. pki points at files on purpose: the test pastes the
# PEMs into the separate fields. Only "admins" may reach the LAN, and only on port 80.
cat > opnsense/config.yaml <<YAML
pki:
  ca: /etc/nebula/ca.crt
  cert: /etc/nebula/host.crt
  key: /etc/nebula/host.key
static_host_map:
  "10.99.0.1": ["$HOST_ADDR:$PORT"]
lighthouse:
  hosts: ["10.99.0.1"]
punchy:
  punch: true
listen:
  host: 0.0.0.0
  port: 0
tun:
  dev: nebula1
logging:
  level: info
firewall:
  outbound:
    - {port: any, proto: any, host: any}
  inbound:
    - {port: any, proto: icmp, host: any, local_cidr: 0.0.0.0/0}
    - {port: 80, proto: tcp, group: admins, local_cidr: 192.168.56.0/24}
YAML
chmod -R go-rwx "$OUT"
echo "$OUT"
