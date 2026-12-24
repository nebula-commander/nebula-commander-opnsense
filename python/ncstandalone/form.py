"""
A Nebula config from a short form, for admins who don't have a config.yaml to hand.

The form covers what a node needs to join a plain Nebula network; anything more unusual is
what pasting a config.yaml is for. Validated here (not only in the browser), then the result
goes through store.save like a pasted config, `nebula -test` included.

    {
      "lighthouses":   [{"ip": "10.99.0.1", "addresses": ["203.0.113.10:4242"]}],
      "am_lighthouse": false,
      "listen_port":   0,
      "punchy":        true,
      "unsafe_routes": [{"route": "192.168.20.0/24", "via": "10.99.0.5"}],
      "inbound":       [{"port": "any", "proto": "icmp", "kind": "any", "value": "",
                         "local_cidr": ""}],
    }

Outbound is always allowed (Nebula's usual default; replies to inbound flows are tracked
either way). inbound "kind": any (any host), group, cidr or host (a certificate name).
"""
from __future__ import annotations

import ipaddress
import re

from .store import StoreError

PROTOS = ("any", "tcp", "udp", "icmp")
KINDS = ("any", "group", "cidr", "host")
_PORT_RE = re.compile(r"^(any|\d{1,5}(-\d{1,5})?)$")
_NAME_RE = re.compile(r"^[A-Za-z0-9_.@:-]{1,64}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
MAX_ROWS = 64

DEFAULT_FORM = {
    "lighthouses": [],
    "am_lighthouse": False,
    "listen_port": 0,
    "punchy": True,
    "unsafe_routes": [],
    "inbound": [{"port": "any", "proto": "icmp", "kind": "any", "value": "", "local_cidr": ""}],
}


def _blank(row: dict) -> bool:
    return all((not v) if isinstance(v, (list, bool)) else not str(v or "").strip() for v in row.values())


def _rows(form: dict, key: str) -> list:
    """The rows of a table, without the empty ones the GUI leaves behind."""
    rows = form.get(key) or []
    if not isinstance(rows, list):
        raise StoreError(f"{key} must be a list.")
    if len(rows) > MAX_ROWS:
        raise StoreError(f"Too many {key.replace('_', ' ')}.")
    return [r for r in rows if isinstance(r, dict) and not _blank(r)]


def _ip(value, what: str) -> str:
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        raise StoreError(f"{what}: {value!r} is not an IP address.")


def _cidr(value, what: str) -> str:
    try:
        return str(ipaddress.ip_network(str(value).strip(), strict=False))
    except ValueError:
        raise StoreError(f"{what}: {value!r} is not a network (CIDR).")


def _address(value: str, what: str) -> str:
    """host:port or [v6]:port, as Nebula's static_host_map wants it."""
    value = str(value).strip()
    m = re.match(r"^\[([0-9A-Fa-f:.]+)\]:(\d{1,5})$", value) or re.match(r"^([^:\s]+):(\d{1,5})$", value)
    if not m:
        raise StoreError(f"{what}: {value!r} must be host:port (or [IPv6]:port).")
    host, port = m.group(1), int(m.group(2))
    if not 1 <= port <= 65535:
        raise StoreError(f"{what}: port {port} is out of range.")
    if ":" in host:
        _ip(host, what)
    elif not _HOST_RE.match(host):
        raise StoreError(f"{what}: {host!r} is not a host name or address.")
    return value


def _port(value) -> "str | int":
    value = str(value if value is not None else "any").strip().lower() or "any"
    if not _PORT_RE.match(value):
        raise StoreError(f"Firewall rule port {value!r}: use any, a port, or a range like 8000-8100.")
    if value == "any":
        return "any"
    parts = [int(p) for p in value.split("-")]
    if any(not 0 <= p <= 65535 for p in parts) or (len(parts) == 2 and parts[0] > parts[1]):
        raise StoreError(f"Firewall rule port {value!r} is out of range.")
    return parts[0] if len(parts) == 1 else value


def normalize_form(form) -> dict:
    """The form with every value checked and in canonical shape. Raises StoreError."""
    if not isinstance(form, dict):
        raise StoreError("Invalid form.")
    out = {
        "am_lighthouse": bool(form.get("am_lighthouse")),
        "punchy": bool(form.get("punchy", True)),
    }
    try:
        port = int(str(form.get("listen_port", 0) or 0).strip() or 0)
    except ValueError:
        raise StoreError("Listen port must be a number.")
    if not 0 <= port <= 65535:
        raise StoreError("Listen port must be between 0 and 65535.")
    out["listen_port"] = port

    lighthouses = []
    for i, row in enumerate(_rows(form, "lighthouses"), 1):
        what = f"Lighthouse {i}"
        addresses = row.get("addresses") or []
        if isinstance(addresses, str):
            addresses = [a for a in re.split(r"[,\s]+", addresses) if a]
        if not isinstance(addresses, list):
            raise StoreError(f"{what}: invalid addresses.")
        lighthouses.append({"ip": _ip(row.get("ip"), what), "addresses": [_address(a, what) for a in addresses]})
    if not lighthouses and not out["am_lighthouse"]:
        raise StoreError("Add at least one lighthouse (its overlay IP and public address), "
                         "or make this firewall a lighthouse.")
    if not out["am_lighthouse"] and not any(lh["addresses"] for lh in lighthouses):
        raise StoreError("At least one lighthouse needs a public address (host:port) to reach it by.")
    out["lighthouses"] = lighthouses

    routes = []
    for i, row in enumerate(_rows(form, "unsafe_routes"), 1):
        what = f"Route {i}"
        routes.append({"route": _cidr(row.get("route"), what), "via": _ip(row.get("via"), what)})
    out["unsafe_routes"] = routes

    rules = []
    for i, row in enumerate(_rows(form, "inbound"), 1):
        what = f"Firewall rule {i}"
        proto = str(row.get("proto") or "any").strip().lower()
        if proto not in PROTOS:
            raise StoreError(f"{what}: protocol must be one of {', '.join(PROTOS)}.")
        kind = str(row.get("kind") or "any").strip().lower()
        if kind not in KINDS:
            raise StoreError(f"{what}: 'from' must be one of {', '.join(KINDS)}.")
        value = str(row.get("value") or "").strip()
        if kind == "cidr":
            value = _cidr(value, what)
        elif kind in ("group", "host"):
            if not _NAME_RE.match(value):
                raise StoreError(f"{what}: enter the {kind} name.")
        else:
            value = ""
        local = str(row.get("local_cidr") or "").strip()
        rules.append({
            "port": _port(row.get("port")),
            "proto": proto,
            "kind": kind,
            "value": value,
            "local_cidr": _cidr(local, what) if local else "",
        })
    out["inbound"] = rules
    return out


def config_from_form(form: dict) -> dict:
    """A Nebula config (without pki, which store.save fills in) from a normalized form."""
    f = normalize_form(form)
    static_host_map = {lh["ip"]: lh["addresses"] for lh in f["lighthouses"] if lh["addresses"]}
    config: dict = {"pki": {}}
    if static_host_map:
        config["static_host_map"] = static_host_map
    config["lighthouse"] = {
        "am_lighthouse": f["am_lighthouse"],
        "interval": 60,
        # A lighthouse must not list lighthouses (Nebula refuses it).
        "hosts": [] if f["am_lighthouse"] else [lh["ip"] for lh in f["lighthouses"]],
    }
    config["listen"] = {"host": "[::]", "port": f["listen_port"]}
    config["punchy"] = {"punch": f["punchy"], "respond": f["punchy"]}
    tun: dict = {}
    if f["unsafe_routes"]:
        tun["unsafe_routes"] = [{"route": r["route"], "via": r["via"]} for r in f["unsafe_routes"]]
    config["tun"] = tun
    config["logging"] = {"level": "info", "format": "text"}
    inbound = []
    for r in f["inbound"]:
        rule: dict = {"port": r["port"], "proto": r["proto"]}
        if r["kind"] == "any":
            rule["host"] = "any"
        elif r["kind"] == "group":
            rule["group"] = r["value"]
        elif r["kind"] == "cidr":
            rule["cidr"] = r["value"]
        else:
            rule["host"] = r["value"]
        if r["local_cidr"]:
            rule["local_cidr"] = r["local_cidr"]
        inbound.append(rule)
    config["firewall"] = {
        "outbound": [{"port": "any", "proto": "any", "host": "any"}],
        "inbound": inbound,
    }
    return config
