"""
Standalone configs on disk, one directory per config:

    <base>/<id>/config.yaml   the config as Nebula runs it (0600: it holds the private key)
    <base>/<id>/meta.json     {"id", "name", "enabled", "created_at", "updated_at"}
    <base>/<id>/status.json   written by the runner

A config is accepted only after `nebula -test` passed on exactly the file that will run, so a
broken config is refused at save time instead of failing (or half-starting) later. Nothing in
the admin's config is changed except:

  - pki.ca / pki.cert / pki.key are stored inline (PEM text), taken from the separate PEM
    fields when given, so the config does not depend on files elsewhere on the host;
  - tun.dev is set to nb-<id>, so every device name is unique and recognisable (ncclient's own
    devices are nc-*);
  - local_api.control.socket gets a per-network path when the config sets none (and the
    caller passes control_socket_dir): Nebula 1.12+ otherwise has every instance on the host
    try the same /var/run/nebula/ctl.sock.

The firewall section is the admin's and is never touched: Nebula loads it before the tun
device exists, and a config without inbound rules drops all inbound traffic.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import secrets
import shutil
import subprocess  # nosec B404 - fixed argv, shell=False
import tempfile
from typing import Iterable, Optional

import yaml

from .certs import CERT_MARKER, cert_details

TUN_PREFIX = "nb-"
MAX_CONFIG_BYTES = 256 * 1024
_ID_RE = re.compile(r"^[0-9a-f]{8}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,31}$")


class StoreError(Exception):
    """A user-facing reason the config was refused."""


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tun_dev_for(entry_id: str) -> str:
    return TUN_PREFIX + entry_id


def valid_id(entry_id: str) -> bool:
    return bool(_ID_RE.match(entry_id or ""))


# --- YAML: write PEM blocks as literal blocks, so the stored file stays readable ------------

class _Dumper(yaml.SafeDumper):
    pass


def _str_representer(dumper, value):
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_Dumper.add_representer(str, _str_representer)


def dump_yaml(data: dict) -> str:
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, default_flow_style=False, allow_unicode=True)


# --- reading -----------------------------------------------------------------------------

def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_file(path: str, content: str, mode: int) -> None:
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def write_json(path: str, data: dict, mode: int = 0o600) -> None:
    _write_file(path, json.dumps(data, indent=2, sort_keys=True) + "\n", mode)


def list_entries(base: str) -> list[dict]:
    """Every saved config, oldest first: meta plus "dir", "config_path" and "tun_dev"."""
    out = []
    try:
        names = os.listdir(base)
    except OSError:
        return out
    for entry_id in names:
        d = os.path.join(base, entry_id)
        if not valid_id(entry_id) or not os.path.isfile(os.path.join(d, "config.yaml")):
            continue
        meta = _read_json(os.path.join(d, "meta.json"))
        out.append({
            "id": entry_id,
            "name": str(meta.get("name") or entry_id),
            "enabled": bool(meta.get("enabled", True)),
            "created_at": meta.get("created_at") or "",
            "form": meta.get("form") if isinstance(meta.get("form"), dict) else None,
            "updated_at": meta.get("updated_at") or "",
            "dir": d,
            "config_path": os.path.join(d, "config.yaml"),
            "tun_dev": tun_dev_for(entry_id),
        })
    out.sort(key=lambda e: (e["created_at"], e["id"]))
    return out


def find_entry(base: str, entry_id: str) -> Optional[dict]:
    for e in list_entries(base):
        if e["id"] == entry_id:
            return e
    return None


def listen_port_of(config_path: str) -> Optional[int]:
    try:
        with open(config_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        port = (data.get("listen") or {}).get("port")
        return int(port) if port is not None else None
    except (OSError, ValueError, TypeError, yaml.YAMLError, AttributeError):
        return None


def load_config(config_path: str) -> dict:
    try:
        with open(config_path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, yaml.YAMLError):
        return {}


# --- saving ------------------------------------------------------------------------------

def _pem(field: str, given: Optional[str], from_config, marker_ok, keep: Optional[str] = None) -> str:
    """The PEM for pki.<field>: the separate field wins, else inline PEM in the config, else
    (replacing a saved config) the PEM it already had."""
    given = (given or "").strip()
    if given:
        if not marker_ok(given):
            raise StoreError(f"The {field} you entered is not a Nebula {_LABEL[field]}.")
        return given + "\n"
    if isinstance(from_config, str) and "-----BEGIN" in from_config:
        if not marker_ok(from_config):
            raise StoreError(f"pki.{field} in the config is not a Nebula {_LABEL[field]}.")
        return from_config.strip() + "\n"
    if keep and marker_ok(keep):
        return keep.strip() + "\n"
    if isinstance(from_config, str) and from_config.strip():
        raise StoreError(
            f"pki.{field} points to a file ({from_config.strip()}). Paste or upload the "
            f"{_LABEL[field]} itself.")
    raise StoreError(f"The config has no pki.{field}: paste or upload the {_LABEL[field]}.")


_LABEL = {"ca": "CA certificate", "cert": "host certificate", "key": "host private key"}


def _is_cert(pem: str) -> bool:
    return CERT_MARKER in pem


def _is_key(pem: str) -> bool:
    return "NEBULA" in pem and "PRIVATE KEY" in pem


def normalize(config_text: str, entry_id: str, ca: Optional[str] = None,
              cert: Optional[str] = None, key: Optional[str] = None,
              keep_pki: Optional[dict] = None, control_socket_dir: Optional[str] = None) -> dict:
    """The config as it will run: PEMs inline, tun.dev = nb-<id>. keep_pki: the pki section
    of the config being replaced, used for PEMs neither the fields nor the config give.
    Raises StoreError."""
    if not (config_text or "").strip():
        raise StoreError("Paste or upload a Nebula config.yaml.")
    if len(config_text.encode("utf-8")) > MAX_CONFIG_BYTES:
        raise StoreError("The config is too large.")
    try:
        data = yaml.safe_load(config_text)
    except yaml.YAMLError as e:
        raise StoreError(f"The config is not valid YAML: {e}")
    if not isinstance(data, dict):
        raise StoreError("The config must be a YAML mapping (a Nebula config.yaml).")

    pki = data.get("pki")
    if pki is None:
        pki = {}
    if not isinstance(pki, dict):
        raise StoreError("pki must be a mapping.")
    keep = keep_pki if isinstance(keep_pki, dict) else {}
    pki["ca"] = _pem("ca", ca, pki.get("ca"), _is_cert, keep.get("ca"))
    pki["cert"] = _pem("cert", cert, pki.get("cert"), _is_cert, keep.get("cert"))
    pki["key"] = _pem("key", key, pki.get("key"), _is_key, keep.get("key"))
    data["pki"] = pki

    tun = data.get("tun")
    if tun is None:
        tun = {}
    if not isinstance(tun, dict):
        raise StoreError("tun must be a mapping.")
    tun["dev"] = tun_dev_for(entry_id)
    data["tun"] = tun

    if control_socket_dir:
        local_api = data.get("local_api")
        if local_api is None:
            local_api = data["local_api"] = {}
        if isinstance(local_api, dict):
            control = local_api.get("control")
            if control is None:
                control = local_api["control"] = {}
            if isinstance(control, dict) and not control.get("socket"):
                control["socket"] = os.path.join(control_socket_dir, f"{tun_dev_for(entry_id)}.ctl.sock")

    listen = data.get("listen") or {}
    if not isinstance(listen, dict):
        raise StoreError("listen must be a mapping.")
    if "port" in listen:
        try:
            port = int(listen["port"])
        except (TypeError, ValueError):
            raise StoreError("listen.port must be a number.")
        if not 0 <= port <= 65535:
            raise StoreError("listen.port must be between 0 and 65535.")
    return data


def _nebula_test(nebula: str, config_path: str) -> None:
    try:
        r = subprocess.run(  # nosec B603
            [nebula, "-test", "-config", config_path],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise StoreError(f"Could not run Nebula to check the config: {e}")
    if r.returncode != 0:
        lines = [ln for ln in ((r.stderr or "") + "\n" + (r.stdout or "")).splitlines() if ln.strip()]
        detail = "\n".join(lines[-5:]) or f"exit code {r.returncode}"
        raise StoreError(f"Nebula rejected the config:\n{detail}")


def save(base: str, *, name: str, config_text: str, nebula: str, nebula_cert: str,
         ca: Optional[str] = None, cert: Optional[str] = None, key: Optional[str] = None,
         entry_id: Optional[str] = None, used_ports: Iterable[int] = (),
         form: Optional[dict] = None, control_socket_dir: Optional[str] = None) -> dict:
    """Validate and store a config (a new one, or a replacement for entry_id).
    form: build the config from the structured form (ncstandalone.form) instead of
    config_text; the form, without keys, is kept in meta.json so it can be edited again.
    used_ports: UDP ports other Nebula instances on this host listen on (0 means random and
    never clashes). Returns the saved entry. Raises StoreError."""
    name = (name or "").strip()
    if not _NAME_RE.match(name):
        raise StoreError("Give the network a name: letters, digits, space, dot, dash or "
                         "underscore, up to 32 characters.")
    existing = list_entries(base)
    old = None
    if entry_id is not None:
        old = next((e for e in existing if e["id"] == entry_id), None)
        if old is None:
            raise StoreError(f"No standalone network {entry_id!r}.")
    if any(e["name"].lower() == name.lower() and e["id"] != entry_id for e in existing):
        raise StoreError(f"There is already a standalone network named {name!r}.")

    new_id = entry_id or secrets.token_hex(4)
    while entry_id is None and any(e["id"] == new_id for e in existing):
        new_id = secrets.token_hex(4)
    saved_form = None
    if form is not None:
        from .form import config_from_form, normalize_form  # form imports StoreError from here
        saved_form = normalize_form(form)
        config_text = dump_yaml(config_from_form(saved_form))
    keep_pki = (load_config(old["config_path"]).get("pki") or {}) if old else None
    data = normalize(config_text, new_id, ca=ca, cert=cert, key=key, keep_pki=keep_pki,
                     control_socket_dir=control_socket_dir)

    port = int((data.get("listen") or {}).get("port") or 0)
    if port:
        taken = {int(p) for p in used_ports if p}
        taken |= {listen_port_of(e["config_path"]) or 0 for e in existing if e["id"] != entry_id}
        if port in taken:
            raise StoreError(f"UDP port {port} is already used by another Nebula network on this "
                             "firewall. Set listen.port to a free port, or 0 for a random one.")

    host = cert_details(data["pki"]["cert"], nebula_cert)
    if host.get("is_ca"):
        raise StoreError("The host certificate is a CA certificate: use the host's own certificate.")

    os.makedirs(base, mode=0o700, exist_ok=True)
    os.chmod(base, 0o700)
    staging = tempfile.mkdtemp(prefix=".new-", dir=base)
    try:
        os.chmod(staging, 0o700)
        config_path = os.path.join(staging, "config.yaml")
        _write_file(config_path, dump_yaml(data), 0o600)
        _nebula_test(nebula, config_path)
        now = _now()
        meta = {
            "id": new_id,
            "name": name,
            "enabled": old["enabled"] if old else True,
            "created_at": old["created_at"] if old else now,
            "updated_at": now,
        }
        if saved_form is not None:
            meta["form"] = saved_form
        write_json(os.path.join(staging, "meta.json"), meta)
        final = os.path.join(base, new_id)
        if old:
            # Swap in place: the runner sees a changed config.yaml and restarts that Nebula.
            os.replace(config_path, os.path.join(final, "config.yaml"))
            os.replace(os.path.join(staging, "meta.json"), os.path.join(final, "meta.json"))
        else:
            os.rename(staging, final)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return find_entry(base, new_id) or {}


def set_enabled(base: str, entry_id: str, enabled: bool) -> dict:
    e = find_entry(base, entry_id)
    if e is None:
        raise StoreError(f"No standalone network {entry_id!r}.")
    path = os.path.join(e["dir"], "meta.json")
    meta = _read_json(path)
    meta.update({"id": entry_id, "name": e["name"], "enabled": bool(enabled), "updated_at": _now()})
    meta.setdefault("created_at", e["created_at"])
    write_json(path, meta)
    return find_entry(base, entry_id) or {}


def remove(base: str, entry_id: str) -> str:
    """Delete a config; the runner stops its Nebula within seconds."""
    e = find_entry(base, entry_id)
    if e is None:
        raise StoreError(f"No standalone network {entry_id!r}.")
    shutil.rmtree(e["dir"])
    return entry_id
