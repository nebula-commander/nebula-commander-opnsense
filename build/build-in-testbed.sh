#!/bin/sh
#
# Host side: build the plugin package inside the testbed's OPNsense guest and copy it back.
#
#   build/build-in-testbed.sh [<service-repo-rev>]
#
# Exports nebula-commander-service's ncclient/ at <rev> (default HEAD) with `git archive`,
# so only committed code is packaged, plus this repository's working tree, to the guest
# over SSH, runs build/build-pkg.sh there and puts the .pkg into build/out/.
#
# Environment:
#   SERVICE_REPO   nebula-commander-service checkout (default: ../nebula-commander-service)
#   TESTBED        testbed checkout (default: ../testbed), for its SSH key
#   OPN_SSH_PORT   the guest's forwarded SSH port (default 2226)

set -eu

REPO=$(cd "$(dirname "$0")/.." && pwd)
SERVICE_REPO=${SERVICE_REPO:-$REPO/../nebula-commander-service}
TESTBED=${TESTBED:-$REPO/../testbed}
PORT=${OPN_SSH_PORT:-2226}
REV=${1:-HEAD}

KEY=$TESTBED/.state/id_testbed
[ -f "$KEY" ] || { echo "no testbed SSH key at $KEY (./suite.sh install opnsense first)" >&2; exit 1; }
SSH="ssh -i $KEY -p $PORT -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o BatchMode=yes -o LogLevel=ERROR root@localhost"

SHA=$(git -C "$SERVICE_REPO" rev-parse --verify "$REV^{commit}")
DESC=$(git -C "$SERVICE_REPO" describe --tags --always "$SHA" 2>/dev/null || echo "$SHA")
echo "ncclient: $DESC ($SHA)"

$SSH 'rm -rf /root/nc-build && mkdir -p /root/nc-build/ncclient-src'
git -C "$SERVICE_REPO" -c core.autocrlf=false archive --format=tar "$SHA" ncclient |
    $SSH 'tar -C /root/nc-build/ncclient-src -xf -'
tar -C "$REPO" --exclude=.git --exclude=build/out --exclude='net/nebula-commander/src/lib' \
    --exclude='net/nebula-commander/src/libexec' --exclude='net/nebula-commander/work' -cf - . |
    $SSH 'mkdir -p /root/nc-build/plugin && tar -C /root/nc-build/plugin -xf -'

PKG=$($SSH "sh /root/nc-build/plugin/build/build-pkg.sh --ncclient /root/nc-build/ncclient-src/ncclient --ncclient-rev '$DESC $SHA' --out /root/nc-build/out" | tail -1)
mkdir -p "$REPO/build/out"
$SSH "cat '$PKG'" > "$REPO/build/out/$(basename "$PKG")"
echo "$REPO/build/out/$(basename "$PKG")"
