#!/bin/sh
#
# CI: make a plain FreeBSD 15 VM build the plugin the way an OPNsense host does.
#
# build-pkg.sh records the package's dependencies from what is installed (pkg query), so the
# Python packages must be OPNsense's own: they come from OPNsense's package repository,
# checked against its published fingerprints (copied from an OPNsense 26.7 install), with
# FreeBSD's repository switched off so the two never mix.
#
#   OPNSENSE_SERIES   the release series to build against (default 26.7)

set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
SERIES=${OPNSENSE_SERIES:-26.7}
FP=/usr/local/etc/pkg/fingerprints/OPNsense

mkdir -p "$FP/trusted" "$FP/revoked" /usr/local/etc/pkg/repos
cp "$HERE"/opnsense-fingerprints/* "$FP/trusted/"
cat > /usr/local/etc/pkg/repos/OPNsense.conf <<CONF
OPNsense: {
  url: "https://pkg.opnsense.org/\${ABI}/$SERIES/latest",
  signature_type: "fingerprints",
  fingerprints: "$FP",
  enabled: yes
}
CONF
echo 'FreeBSD: { enabled: no }' > /usr/local/etc/pkg/repos/FreeBSD.conf
echo 'FreeBSD-base: { enabled: no }' > /usr/local/etc/pkg/repos/FreeBSD-base.conf

export ASSUME_ALWAYS_YES=yes
pkg update -f
# The plugin's dependencies (see net/nebula-commander/Makefile), PHP for `php -l`.
pkg install -r OPNsense python313 py313-requests py313-pyyaml py313-cryptography php85
# The framework reads the Python version from python3.
ln -sf python3.13 /usr/local/bin/python3
/usr/local/bin/python3 -V
php -v | head -1
