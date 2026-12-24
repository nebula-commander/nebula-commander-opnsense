#!/usr/local/bin/python3
"""
configd backend of the Nebula Commander plugin: every GUI action ends up here, as root.

Thin JSON wrapper around ncclient's ncclient.core.service_api (the same functions the
desktop apps reach over D-Bus or the named pipe), run against the plugin's ncclient
state in /var/db/nebula-commander. It never talks to Nebula or pf itself: the running
service (rc.d/nebula_commander) picks up enrollments and route choices from settings.json
within seconds, and `poll` asks it to fetch its config right away (SIGUSR1).

    ncctl.py status
    ncctl.py networks
    ncctl.py enroll <server-url> <code>
    ncctl.py remove <network-id>
    ncctl.py poll
    ncctl.py routes [<network-id>]
    ncctl.py accept <network-id> <cidr> [<via>]
    ncctl.py reject <network-id> <cidr>
    ncctl.py standalone-list
    ncctl.py standalone-save <payload-file>     JSON {name, config, ca, cert, key, id, form}
    ncctl.py standalone-remove <id>
    ncctl.py standalone-enable <id> <0|1>

Standalone networks are plain Nebula configs (no Nebula Commander server), run by
rc.d/nebula_standalone (python -m ncstandalone run) from /var/db/nebula-commander/standalone.

Prints one JSON object: {"status": "ok", ...} or {"status": "error", "message": "..."}.
Output never includes a device token or a private key.
"""
from __future__ import annotations

import glob
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

LIB_DIR = "/usr/local/lib/nebula-commander"
CONFIG_DIR = "/var/db/nebula-commander"
OUTPUT_DIR = os.path.join(CONFIG_DIR, "nebula")
CHILD_PIDFILE = "/var/run/nebula_commander.child.pid"
NEBULA = "/usr/local/libexec/nebula-commander/nebula"
NEBULA_CERT = "/usr/local/libexec/nebula-commander/nebula-cert"
ROUTING_STATE_DIR = "/var/run/ncclient/routing"
STANDALONE_DIR = os.path.join(CONFIG_DIR, "standalone")
NEBULA_RUN_DIR = "/var/run/nebula"   # Nebula's local_api socket directory
STANDALONE_CHILD_PIDFILE = "/var/run/nebula_standalone.child.pid"
# The API controller writes the save payload here (it holds a private key, so it never goes
# on a command line): /tmp/ncsa-XXXXXX, a regular file, read once and deleted.
PAYLOAD_DIR = "/tmp"
PAYLOAD_RE = re.compile(r"^ncsa-[A-Za-z0-9]{1,32}$")
MAX_PAYLOAD = 1024 * 1024
OPNSENSE_CONFIG = "/conf/config.xml"

# Same environment as /usr/local/sbin/ncclient, so both see the same enrollments.
os.environ.update({
    "NEBULA_COMMANDER_CONFIG_DIR": CONFIG_DIR,
    "NEBULA_COMMANDER_OUTPUT_DIR": OUTPUT_DIR,
    "NEBULA_DEVICE_TOKEN_FILE": os.path.join(CONFIG_DIR, "token"),
    "NCCLIENT_IFGROUP": "nebula",
    "NCCLIENT_ROUTING_STATE_DIR": ROUTING_STATE_DIR,
})
if os.path.isdir(LIB_DIR) and LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)


class CtlError(Exception):
    pass


def _api():
    try:
        from ncclient.core import service_api
    except ImportError as e:
        raise CtlError(f"ncclient is not installed in {LIB_DIR}: {e}")
    return service_api


def _service_pid(pidfile: str = CHILD_PIDFILE) -> int | None:
    try:
        with open(pidfile, encoding="ascii") as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def _poll_now() -> bool:
    pid = _service_pid()
    if pid is None:
        return False
    try:
        os.kill(pid, signal.SIGUSR1)
        return True
    except OSError:
        return False


def _run(argv: list[str], timeout: float = 10) -> str | None:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _nebula_version() -> str:
    out = _run([NEBULA, "-version"]) or ""
    for line in out.splitlines():
        if line.lower().startswith("version:"):
            return line.split(":", 1)[1].strip()
    return ""


def _config(network_dir: str) -> dict:
    try:
        import yaml
        with open(os.path.join(network_dir, "config.yaml"), encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception:
        return {}


def _cert_details(config: dict) -> dict:
    """The host certificate's name, networks, subnets and validity, read with nebula-cert
    (the certificate is inline in config.yaml)."""
    pem = ((config.get("pki") or {}).get("cert") or "")
    if not isinstance(pem, str) or "BEGIN NEBULA CERTIFICATE" not in pem:
        return {}
    with tempfile.NamedTemporaryFile("w", suffix=".crt", delete=True) as f:
        f.write(pem)
        f.flush()
        out = _run([NEBULA_CERT, "print", "-json", "-path", f.name])
    if not out:
        return {}
    try:
        data = json.loads(out)
    except ValueError:
        return {}
    cert = data[0] if isinstance(data, list) and data else data
    details = (cert or {}).get("details") or {}
    return {
        "name": details.get("name") or "",
        "networks": details.get("networks") or details.get("ips") or [],
        "unsafe_networks": details.get("unsafeNetworks") or details.get("subnets") or [],
        "groups": details.get("groups") or [],
        "not_before": details.get("notBefore") or "",
        "not_after": details.get("notAfter") or "",
        "version": (cert or {}).get("version"),
    }


def _routing_state(tun_dev: str) -> dict:
    if not tun_dev:
        return {}
    try:
        with open(os.path.join(ROUTING_STATE_DIR, f"{tun_dev}.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _interface_names() -> dict:
    """OS interface -> (OPNsense key, description) from config.xml, e.g. vtnet1 -> LAN."""
    names = {}
    try:
        root = ET.parse(OPNSENSE_CONFIG).getroot()
    except (OSError, ET.ParseError):
        return names
    interfaces = root.find("interfaces")
    if interfaces is None:
        return names
    for node in interfaces:
        dev = (node.findtext("if") or "").strip()
        if not dev:
            continue
        descr = (node.findtext("descr") or "").strip() or node.tag.upper()
        names[dev] = {"key": node.tag, "descr": descr}
    return names


def _network_dir(api, network_id: str) -> str:
    return api.network_dir(OUTPUT_DIR, network_id)


def _network_view(api, net: dict, with_server: bool) -> dict:
    d = _network_dir(api, net["id"])
    config = _config(d)
    state = _routing_state(net.get("tun_dev") or "")
    view = dict(net)
    view["certificate"] = _cert_details(config)
    view["listen_port"] = ((config.get("listen") or {}).get("port"))
    view["routing"] = {
        "routes": state.get("routes") or [],
        "exit_node": bool(state.get("exit_node")),
        "device_present": bool(state.get("device_present")),
    }
    if with_server:
        view["advertised_routes"] = api.get_advertised_routes(net["id"], first_if_many=False)
    return view


def cmd_status(args: list[str]) -> dict:
    api = _api()
    networks = api.list_networks(OUTPUT_DIR)
    return {
        "running": _service_pid() is not None,
        "standalone_running": _service_pid(STANDALONE_CHILD_PIDFILE) is not None,
        "nebula_version": _nebula_version(),
        "networks": [_network_view(api, n, with_server=False) for n in networks],
        "standalone": _standalone_views(),
    }


def cmd_networks(args: list[str]) -> dict:
    api = _api()
    return {"networks": [_network_view(api, n, with_server=False) for n in api.list_networks(OUTPUT_DIR)]}


def cmd_enroll(args: list[str]) -> dict:
    if len(args) != 2 or not args[0].strip() or not args[1].strip():
        raise CtlError("Enter the server URL and the enrollment code.")
    server, code = args[0].strip(), args[1].strip()
    if not server.lower().startswith(("https://", "http://")):
        server = "https://" + server
    api = _api()
    os.makedirs(CONFIG_DIR, mode=0o700, exist_ok=True)
    result = api.enroll_network(server, code)
    return {"network": result, "service_running": _service_pid() is not None, "polled": _poll_now()}


def cmd_remove(args: list[str]) -> dict:
    if len(args) != 1 or not args[0]:
        raise CtlError("Which network?")
    removed = _api().remove_network(OUTPUT_DIR, args[0])
    return {"removed": removed, "polled": _poll_now()}


def cmd_poll(args: list[str]) -> dict:
    if not _poll_now():
        raise CtlError("The Nebula Commander service is not running.")
    return {"polled": True}


def cmd_routes(args: list[str]) -> dict:
    api = _api()
    networks = api.list_networks(OUTPUT_DIR)
    if args and args[0]:
        networks = [n for n in networks if n["id"] == args[0]]
        if not networks:
            raise CtlError(f"No enrolled network {args[0]!r}.")
    names = _interface_names()

    own_devs = {n.get("tun_dev") for n in networks if n.get("tun_dev")}
    try:
        from ncclient.freebsd.routing import discover_available_subnets
        subnets = discover_available_subnets()
    except Exception:
        subnets = []
    available = []
    for s in subnets:
        if s.get("interface") in own_devs:
            continue
        info = names.get(s.get("interface") or "", {})
        available.append({**s, "descr": info.get("descr") or "", "key": info.get("key") or ""})

    out = []
    for n in networks:
        view = _network_view(api, n, with_server=True)
        offered = api.get_available_routes(OUTPUT_DIR, n["id"], first_if_many=False)
        accepted = {(r.get("route"), r.get("via")) for r in n.get("accepted_subnet_routes") or []}
        view["offered_routes"] = [
            {**r, "accepted": (r.get("route"), r.get("via")) in accepted}
            for r in offered
            if r.get("kind") != "exit"
        ]
        view["offered_exit_nodes"] = [r for r in offered if r.get("kind") == "exit"]
        out.append(view)
    return {"available_subnets": available, "networks": out}


def cmd_accept(args: list[str]) -> dict:
    if len(args) < 2:
        raise CtlError("Which network and route?")
    via = args[2] if len(args) > 2 and args[2] else None
    cidr, via = _api().accept_route(OUTPUT_DIR, args[1], via, args[0])
    return {"route": cidr, "via": via, "polled": _poll_now()}


def cmd_reject(args: list[str]) -> dict:
    if len(args) < 2:
        raise CtlError("Which network and route?")
    _api().reject_route(OUTPUT_DIR, args[1], args[0])
    return {"route": args[1], "polled": _poll_now()}


# --- standalone networks -------------------------------------------------------------------

def _store():
    try:
        from ncstandalone import store
    except ImportError as e:
        raise CtlError(f"ncstandalone is not installed in {LIB_DIR}: {e}")
    return store


def _standalone_views() -> list[dict]:
    store = _store()
    try:
        from ncclient.core.connectivity import interface_ipv4
    except ImportError:
        interface_ipv4 = lambda dev: None
    views = []
    for e in store.list_entries(STANDALONE_DIR):
        config = store.load_config(e["config_path"])
        state = _routing_state(e["tun_dev"])
        status = {}
        try:
            with open(os.path.join(e["dir"], "status.json"), encoding="utf-8") as f:
                status = json.load(f)
        except (OSError, ValueError):
            pass
        cert = _cert_details(config)
        lighthouses = ((config.get("lighthouse") or {}).get("hosts")) or []
        views.append({
            "id": e["id"],
            "name": e["name"],
            "enabled": e["enabled"],
            "tun_dev": e["tun_dev"],
            "overlay_ip": interface_ipv4(e["tun_dev"]) or "",
            "listen_port": (config.get("listen") or {}).get("port"),
            "lighthouses": [str(h) for h in lighthouses] if isinstance(lighthouses, list) else [],
            "am_lighthouse": bool((config.get("lighthouse") or {}).get("am_lighthouse")),
            "certificate": cert,
            "status": {k: status.get(k) for k in ("state", "message", "updated_at")},
            "routing": {
                "routes": state.get("routes") or [],
                "exit_node": bool(state.get("exit_node")),
                "device_present": bool(state.get("device_present")),
            },
            "updated_at": e["updated_at"],
            "form": e.get("form"),
            # For editing a pasted config: everything but the keys and certificates.
            "config_public": "" if e.get("form") else store.dump_yaml({k: v for k, v in config.items() if k != "pki"}),
        })
    return views


def _used_ports() -> list[int]:
    """UDP ports ncclient's networks listen on (theirs come from the server)."""
    store = _store()
    ports = []
    for path in glob.glob(os.path.join(OUTPUT_DIR, "networks", "*", "config.yaml")):
        port = store.listen_port_of(path)
        if port:
            ports.append(port)
    return ports


def _read_payload(path: str) -> dict:
    """The save payload the API controller wrote; only /tmp/ncsa-*, a plain file, read once."""
    if os.path.dirname(path) != PAYLOAD_DIR or not PAYLOAD_RE.match(os.path.basename(path)):
        raise CtlError("Invalid payload path.")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as e:
        raise CtlError(f"Cannot read the payload: {e.strerror}")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > MAX_PAYLOAD:
            raise CtlError("Invalid payload file.")
        with os.fdopen(fd, "r", encoding="utf-8") as f:
            fd = -1
            raw = f.read(MAX_PAYLOAD + 1)
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(path)
        except OSError:
            pass
    try:
        data = json.loads(raw)
    except ValueError:
        raise CtlError("Invalid payload.")
    if not isinstance(data, dict):
        raise CtlError("Invalid payload.")
    return {k: (data.get(k) if isinstance(data.get(k), str) else "") for k in ("id", "name", "config", "ca", "cert", "key", "form")}


def cmd_standalone_list(args: list[str]) -> dict:
    return {
        "running": _service_pid(STANDALONE_CHILD_PIDFILE) is not None,
        "standalone": _standalone_views(),
    }


def cmd_standalone_save(args: list[str]) -> dict:
    if len(args) != 1:
        raise CtlError("Missing payload.")
    p = _read_payload(args[0])
    store = _store()
    entry_id = p["id"].strip() or None
    form = None
    if p["form"].strip():
        try:
            form = json.loads(p["form"])
        except ValueError:
            raise CtlError("Invalid form.")
    if entry_id is not None and not store.valid_id(entry_id):
        raise CtlError("Which standalone network?")
    try:
        entry = store.save(
            STANDALONE_DIR, name=p["name"], config_text=p["config"], nebula=NEBULA, nebula_cert=NEBULA_CERT,
            ca=p["ca"] or None, cert=p["cert"] or None, key=p["key"] or None,
            entry_id=entry_id, used_ports=_used_ports(), form=form,
            control_socket_dir=NEBULA_RUN_DIR,
        )
    except store.StoreError as e:
        raise CtlError(str(e))
    return {"saved": {"id": entry["id"], "name": entry["name"], "tun_dev": entry["tun_dev"]},
            "service_running": _service_pid(STANDALONE_CHILD_PIDFILE) is not None}


def cmd_standalone_remove(args: list[str]) -> dict:
    store = _store()
    if len(args) != 1 or not store.valid_id(args[0]):
        raise CtlError("Which standalone network?")
    try:
        return {"removed": store.remove(STANDALONE_DIR, args[0])}
    except store.StoreError as e:
        raise CtlError(str(e))


def cmd_standalone_enable(args: list[str]) -> dict:
    store = _store()
    if len(args) != 2 or not store.valid_id(args[0]) or args[1] not in ("0", "1"):
        raise CtlError("Which standalone network, and enable or disable?")
    try:
        e = store.set_enabled(STANDALONE_DIR, args[0], args[1] == "1")
    except store.StoreError as e:
        raise CtlError(str(e))
    return {"id": e["id"], "enabled": e["enabled"]}


COMMANDS = {
    "status": cmd_status,
    "networks": cmd_networks,
    "enroll": cmd_enroll,
    "remove": cmd_remove,
    "poll": cmd_poll,
    "routes": cmd_routes,
    "accept": cmd_accept,
    "reject": cmd_reject,
    "standalone-list": cmd_standalone_list,
    "standalone-save": cmd_standalone_save,
    "standalone-remove": cmd_standalone_remove,
    "standalone-enable": cmd_standalone_enable,
}


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in COMMANDS:
        print(json.dumps({"status": "error", "message": f"usage: ncctl.py {{{','.join(COMMANDS)}}} ..."}))
        return 2
    # configd fills missing %s parameters with empty strings: drop trailing empties.
    args = list(argv[1:])
    while args and args[-1] == "":
        args.pop()
    try:
        result = COMMANDS[argv[0]](args)
        print(json.dumps({"status": "ok", **result}))
        return 0
    except CtlError as e:
        msg = str(e)
    except Exception as e:  # ServiceApiError and friends carry a user-facing .message
        msg = getattr(e, "message", None) or f"{type(e).__name__}: {e}"
    print(json.dumps({"status": "error", "message": msg}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
