import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

NEBULA = shutil.which("nebula")
NEBULA_CERT = shutil.which("nebula-cert")
# CI sets this: there, tests that need the real binaries must run, not skip.
if os.environ.get("NC_REQUIRE_NEBULA") and not (NEBULA and NEBULA_CERT):
    raise RuntimeError("NC_REQUIRE_NEBULA is set but nebula/nebula-cert are not on PATH")

needs_nebula = pytest.mark.skipif(not (NEBULA and NEBULA_CERT), reason="nebula/nebula-cert not installed")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


@pytest.fixture(scope="session")
def pki(tmp_path_factory):
    """A real CA plus a router cert (with a LAN subnet and the exit route) and a plain host."""
    d = tmp_path_factory.mktemp("pki")
    run = lambda *a: subprocess.run([NEBULA_CERT, *a], cwd=d, check=True, capture_output=True)
    run("ca", "-name", "test-ca", "-out-crt", "ca.crt", "-out-key", "ca.key")
    run("sign", "-name", "router", "-networks", "10.77.0.2/24",
        "-unsafe-networks", "192.168.56.0/24,0.0.0.0/0", "-groups", "routers",
        "-ca-crt", "ca.crt", "-ca-key", "ca.key", "-out-crt", "router.crt", "-out-key", "router.key")
    run("sign", "-name", "plain", "-networks", "10.77.0.3/24",
        "-ca-crt", "ca.crt", "-ca-key", "ca.key", "-out-crt", "plain.crt", "-out-key", "plain.key")
    return {
        "ca": _read(d / "ca.crt"),
        "ca_key": _read(d / "ca.key"),
        "router_crt": _read(d / "router.crt"),
        "router_key": _read(d / "router.key"),
        "plain_crt": _read(d / "plain.crt"),
        "plain_key": _read(d / "plain.key"),
        "dir": d,
    }


CONFIG = """\
pki:
  ca: /etc/nebula/ca.crt
  cert: /etc/nebula/host.crt
  key: /etc/nebula/host.key
static_host_map:
  "10.77.0.1": ["203.0.113.10:4242"]
lighthouse:
  hosts: ["10.77.0.1"]
listen:
  host: 0.0.0.0
  port: {port}
tun:
  dev: nebula1
firewall:
  outbound:
    - port: any
      proto: any
      host: any
  inbound:
    - port: 443
      proto: tcp
      group: admins
"""
