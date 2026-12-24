"""Read a Nebula certificate (v1 or v2) with `nebula-cert print -json`."""
from __future__ import annotations

import json
import os
import subprocess  # nosec B404 - fixed argv, shell=False
import tempfile

CERT_MARKER = "BEGIN NEBULA CERTIFICATE"
EXIT_ROUTES = ("0.0.0.0/0", "::/0")


def cert_details(pem: str, nebula_cert: str) -> dict:
    """Name, networks, unsafe networks, groups and validity of the first certificate in pem;
    {} when it can't be read."""
    if not isinstance(pem, str) or CERT_MARKER not in pem:
        return {}
    fd, path = tempfile.mkstemp(suffix=".crt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(pem)
        r = subprocess.run(  # nosec B603
            [nebula_cert, "print", "-json", "-path", path],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if r.returncode != 0:
        return {}
    try:
        data = json.loads(r.stdout)
    except ValueError:
        return {}
    cert = data[0] if isinstance(data, list) and data else data
    if not isinstance(cert, dict):
        return {}
    details = cert.get("details") or {}
    return {
        "name": details.get("name") or "",
        "networks": details.get("networks") or details.get("ips") or [],
        "unsafe_networks": details.get("unsafeNetworks") or details.get("subnets") or [],
        "groups": details.get("groups") or [],
        "not_before": details.get("notBefore") or "",
        "not_after": details.get("notAfter") or "",
        "is_ca": bool(details.get("isCa")),
        "version": cert.get("version"),
    }
