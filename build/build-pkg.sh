#!/bin/sh
#
# Build os-nebula-commander-<version>.pkg. Runs ON a FreeBSD/OPNsense amd64 host (as root:
# `make package` installs missing PLUGIN_DEPENDS with pkg), from a copy of this repository:
#
#   build/build-pkg.sh --ncclient <dir> [--ncclient-rev <rev>] [--out <dir>]
#
#   --ncclient      a directory holding the ncclient Python package (the `ncclient/` folder
#                   of nebula-commander-service at the pinned revision); build-in-testbed.sh
#                   exports it with `git archive`
#   --ncclient-rev  recorded in the package as /usr/local/lib/nebula-commander/NCCLIENT_REVISION
#   --out           where the .pkg goes (default build/out)
#
# Pinned here, and verified before use:
#   - the opnsense/plugins build framework (Mk/, Scripts/, Templates/) at PLUGINS_COMMIT
#   - upstream Nebula NEBULA_VERSION freebsd-amd64, against NEBULA_SHA256
# Downloads are cached in $CACHE (default /var/cache/nc-pkg-build).

set -eu

PLUGINS_COMMIT=deb9d4f040d5ee95e36a19c1c679d9791a13e4b8
NEBULA_VERSION=1.12.0
NEBULA_SHA256=e252d93e90941da5c28be46f80ccd773b409b67ae1a5c343842d2c28d50d0b2e

REPO=$(cd "$(dirname "$0")/.." && pwd)
CACHE=${CACHE:-/var/cache/nc-pkg-build}
OUT=$REPO/build/out
NCCLIENT=
NCCLIENT_REV=unknown

die() { echo "build-pkg: $*" >&2; exit 1; }

while [ $# -gt 0 ]; do
	case "$1" in
	--ncclient) NCCLIENT=$2; shift 2 ;;
	--ncclient-rev) NCCLIENT_REV=$2; shift 2 ;;
	--out) OUT=$2; shift 2 ;;
	*) die "unknown argument: $1" ;;
	esac
done

[ "$(uname -s)" = FreeBSD ] || die "run this on FreeBSD/OPNsense (pkg create needs it)"
[ "$(uname -m)" = amd64 ] || die "only amd64 is supported (the bundled Nebula binary)"
[ -n "$NCCLIENT" ] && [ -f "$NCCLIENT/__main__.py" ] || die "--ncclient must point at the ncclient package directory"

mkdir -p "$CACHE" "$OUT"

sha256_of() { sha256 -q "$1"; }

# --- opnsense/plugins build framework -------------------------------------------------------
PLUGINS_TGZ=$CACHE/opnsense-plugins-$PLUGINS_COMMIT.tar.gz
if [ ! -s "$PLUGINS_TGZ" ]; then
	fetch -q -o "$PLUGINS_TGZ.tmp" "https://github.com/opnsense/plugins/archive/$PLUGINS_COMMIT.tar.gz"
	mv "$PLUGINS_TGZ.tmp" "$PLUGINS_TGZ"
fi

# --- Nebula ---------------------------------------------------------------------------------
NEBULA_TGZ=$CACHE/nebula-$NEBULA_VERSION-freebsd-amd64.tar.gz
if [ ! -s "$NEBULA_TGZ" ]; then
	fetch -q -o "$NEBULA_TGZ.tmp" \
	    "https://github.com/slackhq/nebula/releases/download/v$NEBULA_VERSION/nebula-freebsd-amd64.tar.gz"
	mv "$NEBULA_TGZ.tmp" "$NEBULA_TGZ"
fi
[ "$(sha256_of "$NEBULA_TGZ")" = "$NEBULA_SHA256" ] || {
	rm -f "$NEBULA_TGZ"
	die "Nebula tarball checksum mismatch (removed from the cache)"
}

# --- build tree -----------------------------------------------------------------------------
WORK=$(mktemp -d /tmp/nc-pkg-build.XXXXXX)
trap 'rm -rf "$WORK"' EXIT

tar -xzf "$PLUGINS_TGZ" -C "$WORK"
TREE=$WORK/plugins-$PLUGINS_COMMIT
[ -f "$TREE/Mk/plugins.mk" ] || die "unexpected opnsense/plugins archive layout"
mkdir -p "$TREE/net"
# The framework's own plugins are not needed: build only ours.
cp -Rp "$REPO/net/nebula-commander" "$TREE/net/nebula-commander"
PLUGIN=$TREE/net/nebula-commander
rm -rf "$PLUGIN/src/lib" "$PLUGIN/src/libexec" "$PLUGIN/work"

# ncclient: pure Python, no compiled parts; its dependencies come from OPNsense's pkg repo.
mkdir -p "$PLUGIN/src/lib/nebula-commander"
tar -C "$(dirname "$NCCLIENT")" --exclude '__pycache__' --exclude '*.pyc' -cf - "$(basename "$NCCLIENT")" |
    tar -C "$PLUGIN/src/lib/nebula-commander" -xf -
[ "$(basename "$NCCLIENT")" = ncclient ] || mv "$PLUGIN/src/lib/nebula-commander/$(basename "$NCCLIENT")" "$PLUGIN/src/lib/nebula-commander/ncclient"
echo "$NCCLIENT_REV" > "$PLUGIN/src/lib/nebula-commander/NCCLIENT_REVISION"
# ncstandalone (the standalone-network runner) lives in this repo; same library directory.
tar -C "$REPO/python" --exclude '__pycache__' --exclude '*.pyc' -cf - ncstandalone |
    tar -C "$PLUGIN/src/lib/nebula-commander" -xf -
find "$PLUGIN/src/lib" -type d -exec chmod 755 {} +
find "$PLUGIN/src/lib" -type f -exec chmod 644 {} +

mkdir -p "$PLUGIN/src/libexec/nebula-commander"
tar -xzf "$NEBULA_TGZ" -C "$PLUGIN/src/libexec/nebula-commander" nebula nebula-cert
chmod 755 "$PLUGIN/src/libexec/nebula-commander/nebula" "$PLUGIN/src/libexec/nebula-commander/nebula-cert"
"$PLUGIN/src/libexec/nebula-commander/nebula" -version | grep -q "$NEBULA_VERSION" || die "bundled nebula does not run"

# Syntax checks before packaging.
for f in $(find "$PLUGIN/src" -name '*.php' -o -name '*.inc'); do
	php -l "$f" >/dev/null || die "php -l failed: $f"
done
/usr/local/bin/python3 -m py_compile "$PLUGIN/src/opnsense/scripts/nebulacommander/ncctl.py"
/usr/local/bin/python3 -m compileall -q "$PLUGIN/src/lib/nebula-commander/ncstandalone" >/dev/null || die "ncstandalone does not compile"
find "$PLUGIN/src" -name '__pycache__' -type d -prune -exec rm -rf {} +

# Every file gets the build time as its mtime. The framework keeps mtimes (tar -p), and
# OPNsense recompiles a Volt view only when the template is newer than its compiled copy in
# /var/lib/php/cache: a template carrying an older edit or commit time would leave an
# upgraded firewall showing the previous version's page until the next reboot.
find "$PLUGIN" -exec touch -h {} +

# PLUGIN_DEVEL empty: the release package name (os-nebula-commander), not -devel.
make -C "$PLUGIN" package PLUGIN_DEVEL= >"$WORK/make.log" 2>&1 || { cat "$WORK/make.log" >&2; die "make package failed"; }
PKG=$(find "$PLUGIN/work/pkg" -name 'os-nebula-commander*.pkg' | head -1)
[ -n "$PKG" ] || { cat "$WORK/make.log" >&2; die "no package produced"; }
cp "$PKG" "$OUT/"
echo "$OUT/$(basename "$PKG")"
