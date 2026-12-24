"""
Supervise one Nebula per enabled standalone config.

Every pass (default every 2 s, the same cadence as ncclient's Supervisor.reconcile):

  - start Nebula for each enabled config that isn't running (after a backoff if it died);
  - restart it when its config.yaml changed (a replaced config), stop it when the config was
    disabled or removed;
  - publish each running device's routing state through the routing layer (ncclient's
    platform routing module: on OPNsense, ncclient.freebsd.routing writes the JSON file the
    plugin's firewall hook turns into pf rules). The routes are the host certificate's unsafe
    networks: a standalone network has no server, so the certificate is what says which
    subnets this node routes for, and 0.0.0.0/0 or ::/0 in it makes the node an exit node.

Nebula itself loads its firewall before it creates the tun device, so a starting network never
passes traffic its config does not allow. Nebula's output goes to the runner's stdout
(daemon(8) sends it to syslog).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import ipaddress
import os
import subprocess  # nosec B404 - fixed argv, shell=False
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import store
from .certs import cert_details

BACKOFF_START = 5.0
BACKOFF_MAX = 60.0
STOP_TIMEOUT = 5.0


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _file_hash(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


@dataclass
class _Instance:
    entry_id: str
    name: str
    tun_dev: str
    config_path: str
    config_hash: str
    routes: list = field(default_factory=list)
    listen_port: Optional[int] = None
    proc: Optional[subprocess.Popen] = None


EXIT_ROUTES = ("0.0.0.0/0", "::/0")


def _route_sources(host: dict, config: dict) -> list[str]:
    """Who may send through this node's routes, for the host firewall: its own overlay
    network(s), plus the subnets it reaches through other nodes (tun.unsafe_routes), so a
    site-to-site peer's LAN keeps working. Nebula's own `firewall:` section still decides
    which of them get in. A standalone network has no server to name a route's consumers,
    so this keeps one network's routes from being used through another network's device."""
    nets = set()
    candidates = list(host.get("networks") or [])
    for entry in ((config.get("tun") or {}).get("unsafe_routes") or []):
        if isinstance(entry, dict):
            candidates.append(entry.get("route"))
    for value in candidates:
        try:
            net = ipaddress.ip_network(str(value or "").strip(), strict=False)
        except ValueError:
            continue
        if str(net) not in EXIT_ROUTES:
            nets.add(net)
    return [str(n) for n in sorted(nets, key=lambda n: (n.version, n))]


class Runner:
    def __init__(self, base: str, nebula: str, nebula_cert: str, routing=None,
                 log: Callable[[str], None] = print, clock: Callable[[], float] = time.monotonic,
                 popen=subprocess.Popen):
        """routing: a module with apply_routes(unsafe_routes, tun_dev, debug_log, listen_port)
        and withdraw(tun_dev, debug_log), like ncclient.core.platform_routing.module(); None
        to publish nothing."""
        self.base = base
        self.nebula = nebula
        self.nebula_cert = nebula_cert
        self.routing = routing
        self.log = log
        self.clock = clock
        self.popen = popen
        self.instances: dict[str, _Instance] = {}
        self._backoff: dict[str, float] = {}      # entry id -> current delay
        self._retry_at: dict[str, float] = {}     # entry id -> earliest restart
        self._last_status: dict[str, dict] = {}

    # --- status --------------------------------------------------------------------------

    def _status(self, entry: dict, state: str, message: str, pid: Optional[int] = None) -> None:
        status = {"state": state, "message": message, "pid": pid}
        if self._last_status.get(entry["id"]) == status:
            return
        self._last_status[entry["id"]] = status
        try:
            store.write_json(os.path.join(entry["dir"], "status.json"), {**status, "updated_at": _now()}, 0o644)
        except OSError:
            pass  # the directory was just removed

    # --- process control -----------------------------------------------------------------

    def _start(self, entry: dict, config_hash: str) -> None:
        config = store.load_config(entry["config_path"])
        host = cert_details(((config.get("pki") or {}).get("cert") or ""), self.nebula_cert)
        sources = _route_sources(host, config)
        routes = [{"route": r, "sources": sources} for r in host.get("unsafe_networks") or []]
        port = (config.get("listen") or {}).get("port")
        inst = _Instance(entry["id"], entry["name"], entry["tun_dev"], entry["config_path"], config_hash,
                         routes=routes, listen_port=int(port) if isinstance(port, int) else None)
        try:
            inst.proc = self.popen([self.nebula, "-config", entry["config_path"]], stdin=subprocess.DEVNULL)
        except OSError as e:
            self.log(f"standalone {entry['name']}: could not start Nebula: {e}")
            self._status(entry, "error", f"Could not start Nebula: {e}")
            self._schedule_retry(entry["id"])
            return
        self.instances[entry["id"]] = inst
        self.log(f"standalone {entry['name']}: Nebula started on {inst.tun_dev} (pid {inst.proc.pid})")
        self._status(entry, "running", "Nebula is running", inst.proc.pid)

    def _stop(self, inst: _Instance, reason: str) -> None:
        proc = inst.proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=STOP_TIMEOUT)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=STOP_TIMEOUT)
        self.instances.pop(inst.entry_id, None)
        if self.routing is not None:
            self.routing.withdraw(inst.tun_dev, self.log)
        self.log(f"standalone {inst.name}: Nebula stopped ({reason})")

    def _schedule_retry(self, entry_id: str) -> None:
        delay = self._backoff.get(entry_id, BACKOFF_START / 2) * 2
        delay = min(max(delay, BACKOFF_START), BACKOFF_MAX)
        self._backoff[entry_id] = delay
        self._retry_at[entry_id] = self.clock() + delay

    # --- one pass ------------------------------------------------------------------------

    def reconcile(self) -> None:
        entries = {e["id"]: e for e in store.list_entries(self.base)}

        # Removed, disabled or changed: stop.
        for entry_id, inst in list(self.instances.items()):
            entry = entries.get(entry_id)
            if entry is None:
                self._stop(inst, "removed")
                self._last_status.pop(entry_id, None)
                continue
            if not entry["enabled"]:
                self._stop(inst, "disabled")
                continue
            if _file_hash(entry["config_path"]) != inst.config_hash:
                self._stop(inst, "config changed")
                self._backoff.pop(entry_id, None)
                self._retry_at.pop(entry_id, None)

        # Died on its own: record it and back off before the restart.
        for entry_id, inst in list(self.instances.items()):
            code = inst.proc.poll() if inst.proc is not None else -1
            if code is None:
                continue
            self._stop(inst, f"exited with code {code}")
            self._status(entries[entry_id], "error", f"Nebula exited with code {code}; restarting")
            self._schedule_retry(entry_id)

        for entry_id, entry in entries.items():
            if not entry["enabled"]:
                self._status(entry, "disabled", "Disabled")
                continue
            if entry_id in self.instances:
                continue
            if self.clock() < self._retry_at.get(entry_id, 0):
                continue
            config_hash = _file_hash(entry["config_path"])
            if config_hash is None:
                continue
            self._start(entry, config_hash)

        # A running Nebula stays up: reset its backoff once it has survived a full delay.
        for entry_id in list(self._backoff):
            if entry_id in self.instances and self.clock() >= self._retry_at.get(entry_id, 0) + BACKOFF_MAX:
                self._backoff.pop(entry_id, None)
                self._retry_at.pop(entry_id, None)
            elif entry_id not in entries:
                self._backoff.pop(entry_id, None)
                self._retry_at.pop(entry_id, None)

        # Publish every running device (the device and its address only exist once Nebula is
        # up, and a restart recreates it), as ncclient does every poll.
        if self.routing is not None:
            for inst in self.instances.values():
                self.routing.apply_routes(inst.routes, inst.tun_dev, self.log, listen_port=inst.listen_port)

    def stop_all(self) -> None:
        for inst in list(self.instances.values()):
            self._stop(inst, "service stopping")
            entry = store.find_entry(self.base, inst.entry_id)
            if entry is not None:
                self._status(entry, "stopped", "Service stopped")
