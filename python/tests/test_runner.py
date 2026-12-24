import os
import time

import pytest

from conftest import CONFIG, NEBULA, NEBULA_CERT, needs_nebula
from ncstandalone import runner as runner_mod
from ncstandalone import store
from ncstandalone.runner import Runner

pytestmark = needs_nebula


class FakeRouting:
    PUBLISHES_DEVICE = True

    def __init__(self):
        self.applied = []
        self.withdrawn = []

    def apply_routes(self, unsafe_routes, tun_dev, debug_log=None, listen_port=None):
        self.applied.append((tun_dev, sorted(r["route"] for r in unsafe_routes), listen_port))
        self.entries = list(unsafe_routes)

    def withdraw(self, tun_dev, debug_log=None):
        self.withdrawn.append(tun_dev)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def fake_nebula(tmp_path):
    """Stands in for nebula: runs until killed, or exits 3 at once while <dir>/die exists."""
    path = tmp_path / "fake-nebula"
    path.write_text('#!/bin/sh\n[ -e "$(dirname "$0")/die" ] && exit 3\nexec sleep 300\n')
    path.chmod(0o755)
    return str(path)


def _save(base, pki, name="site-b", port=4243, crt="router_crt", key="router_key"):
    return store.save(str(base), name=name, config_text=CONFIG.format(port=port), nebula=NEBULA,
                      nebula_cert=NEBULA_CERT, ca=pki["ca"], cert=pki[crt], key=pki[key])


@pytest.fixture
def setup(tmp_path, fake_nebula):
    base = tmp_path / "standalone"
    routing = FakeRouting()
    clock = Clock()
    logs = []
    r = Runner(str(base), fake_nebula, NEBULA_CERT, routing=routing, log=logs.append, clock=clock)
    yield base, r, routing, clock, logs
    r.stop_all()


def _status(entry):
    return store._read_json(os.path.join(entry["dir"], "status.json"))


def test_starts_and_publishes_cert_routes(setup, pki):
    base, r, routing, clock, logs = setup
    e = _save(base, pki)
    r.reconcile()
    inst = r.instances[e["id"]]
    assert inst.proc.poll() is None
    assert routing.applied[-1] == (e["tun_dev"], ["0.0.0.0/0", "192.168.56.0/24"], 4243)
    # Every route is scoped to this network's own overlay (no server names consumers).
    assert {tuple(x["sources"]) for x in routing.entries} == {("10.77.0.0/24",)}
    assert _status(e)["state"] == "running"
    # Published again on every pass (the device appears after Nebula starts).
    r.reconcile()
    assert len(routing.applied) == 2


def test_host_without_unsafe_networks_publishes_no_routes(setup, pki):
    base, r, routing, clock, logs = setup
    e = _save(base, pki, crt="plain_crt", key="plain_key", port=0)
    r.reconcile()
    assert routing.applied[-1] == (e["tun_dev"], [], 0)


def test_disable_and_remove_stop_nebula_and_withdraw(setup, pki):
    base, r, routing, clock, logs = setup
    e = _save(base, pki)
    r.reconcile()
    proc = r.instances[e["id"]].proc
    store.set_enabled(str(base), e["id"], False)
    r.reconcile()
    assert proc.poll() is not None and e["id"] not in r.instances
    assert routing.withdrawn == [e["tun_dev"]]
    assert _status(e)["state"] == "disabled"

    store.set_enabled(str(base), e["id"], True)
    r.reconcile()
    proc = r.instances[e["id"]].proc
    store.remove(str(base), e["id"])
    r.reconcile()
    assert proc.poll() is not None and r.instances == {}
    assert routing.withdrawn == [e["tun_dev"], e["tun_dev"]]


def test_replaced_config_restarts_nebula(setup, pki):
    base, r, routing, clock, logs = setup
    e = _save(base, pki)
    r.reconcile()
    first = r.instances[e["id"]].proc
    store.save(str(base), name="site-b", config_text=CONFIG.format(port=4299), nebula=NEBULA,
               nebula_cert=NEBULA_CERT, ca=pki["ca"], cert=pki["router_crt"], key=pki["router_key"],
               entry_id=e["id"])
    r.reconcile()
    second = r.instances[e["id"]].proc
    assert first.poll() is not None and second.poll() is None and second.pid != first.pid
    assert routing.applied[-1][2] == 4299


def test_crash_backs_off_then_restarts(setup, pki, fake_nebula):
    base, r, routing, clock, logs = setup
    e = _save(base, pki)
    die = os.path.join(os.path.dirname(fake_nebula), "die")
    open(die, "w").close()
    r.reconcile()                       # starts; exits 3 right away
    r.instances[e["id"]].proc.wait(timeout=5)
    r.reconcile()                       # notices, withdraws, schedules a retry
    assert e["id"] not in r.instances
    assert _status(e)["state"] == "error" and "code 3" in _status(e)["message"]
    assert routing.withdrawn == [e["tun_dev"]]
    r.reconcile()                       # still backing off
    assert e["id"] not in r.instances
    os.remove(die)
    clock.t += runner_mod.BACKOFF_START
    r.reconcile()
    assert r.instances[e["id"]].proc.poll() is None
    assert _status(e)["state"] == "running"


def test_backoff_doubles_up_to_the_cap(setup):
    base, r, routing, clock, logs = setup
    delays = []
    for _ in range(6):
        r._schedule_retry("x")
        delays.append(r._backoff["x"])
    assert delays == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0]


def test_stop_all_stops_everything(setup, pki):
    base, r, routing, clock, logs = setup
    a = _save(base, pki, name="a", port=4250)
    b = _save(base, pki, name="b", port=0, crt="plain_crt", key="plain_key")
    r.reconcile()
    procs = [i.proc for i in r.instances.values()]
    r.stop_all()
    assert all(p.poll() is not None for p in procs)
    assert sorted(routing.withdrawn) == sorted([a["tun_dev"], b["tun_dev"]])
    assert _status(a)["state"] == "stopped"


def test_route_sources_add_subnets_reached_through_other_nodes():
    from ncstandalone.runner import _route_sources
    host = {"networks": ["10.77.0.2/24"]}
    config = {"tun": {"unsafe_routes": [{"route": "172.20.0.0/24", "via": "10.77.0.9"},
                                         {"route": "0.0.0.0/0", "via": "10.77.0.9"}, "junk"]}}
    assert _route_sources(host, config) == ["10.77.0.0/24", "172.20.0.0/24"]
