import os
import stat

import pytest
import yaml

from conftest import CONFIG, NEBULA, NEBULA_CERT, needs_nebula
from ncstandalone import store
from ncstandalone.certs import cert_details

pytestmark = needs_nebula


def _save(base, pki, **kw):
    args = dict(name="site-b", config_text=CONFIG.format(port=4243), nebula=NEBULA, nebula_cert=NEBULA_CERT,
                ca=pki["ca"], cert=pki["router_crt"], key=pki["router_key"])
    args.update(kw)
    return store.save(str(base), **args)


def test_saves_with_separate_pems_inlined_and_tun_renamed(tmp_path, pki):
    e = _save(tmp_path, pki)
    assert e["name"] == "site-b" and e["enabled"] is True
    assert e["tun_dev"] == "nb-" + e["id"]
    data = yaml.safe_load(open(e["config_path"]))
    assert data["tun"]["dev"] == e["tun_dev"]
    assert data["pki"]["ca"].strip() == pki["ca"].strip()
    assert data["pki"]["key"].strip() == pki["router_key"].strip()
    # The admin's firewall is kept exactly.
    assert data["firewall"]["inbound"] == [{"port": 443, "proto": "tcp", "group": "admins"}]
    # It holds the private key: owner-only.
    assert stat.S_IMODE(os.stat(e["config_path"]).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(tmp_path).st_mode) == 0o700


def test_accepts_inline_pems_in_the_config(tmp_path, pki):
    data = yaml.safe_load(CONFIG.format(port=0))
    data["pki"] = {"ca": pki["ca"], "cert": pki["plain_crt"], "key": pki["plain_key"]}
    e = _save(tmp_path, pki, config_text=yaml.safe_dump(data), ca=None, cert=None, key=None)
    assert cert_details(yaml.safe_load(open(e["config_path"]))["pki"]["cert"], NEBULA_CERT)["name"] == "plain"


def test_refuses_pki_paths_without_the_files(tmp_path, pki):
    with pytest.raises(store.StoreError, match="points to a file"):
        _save(tmp_path, pki, ca=None)
    assert store.list_entries(str(tmp_path)) == []


def test_refuses_a_key_in_the_cert_field(tmp_path, pki):
    with pytest.raises(store.StoreError, match="not a Nebula host certificate"):
        _save(tmp_path, pki, cert=pki["router_key"])


def test_refuses_a_ca_as_host_cert(tmp_path, pki):
    with pytest.raises(store.StoreError, match="CA certificate"):
        _save(tmp_path, pki, cert=pki["ca"], key=pki["ca_key"])


def test_nebula_test_rejects_a_mismatched_key_and_nothing_is_saved(tmp_path, pki):
    with pytest.raises(store.StoreError, match="Nebula rejected"):
        _save(tmp_path, pki, key=pki["plain_key"])
    assert store.list_entries(str(tmp_path)) == []
    assert [n for n in os.listdir(tmp_path)] == []   # no staging directory left behind


def test_refuses_invalid_yaml_and_bad_names(tmp_path, pki):
    with pytest.raises(store.StoreError, match="not valid YAML"):
        _save(tmp_path, pki, config_text="pki: [unclosed")
    with pytest.raises(store.StoreError, match="name"):
        _save(tmp_path, pki, name="bad/name")


def test_port_clash_with_ncclient_or_another_standalone(tmp_path, pki):
    with pytest.raises(store.StoreError, match="4243 is already used"):
        _save(tmp_path, pki, used_ports=[4243])
    _save(tmp_path, pki)
    with pytest.raises(store.StoreError, match="4243 is already used"):
        _save(tmp_path, pki, name="other")
    # Port 0 (random) never clashes.
    _save(tmp_path, pki, name="random-a", config_text=CONFIG.format(port=0))
    _save(tmp_path, pki, name="random-b", config_text=CONFIG.format(port=0))


def test_duplicate_name_refused(tmp_path, pki):
    _save(tmp_path, pki)
    with pytest.raises(store.StoreError, match="already a standalone network"):
        _save(tmp_path, pki, config_text=CONFIG.format(port=4250), name="SITE-B")


def test_replace_keeps_id_tun_and_enabled_flag(tmp_path, pki):
    e = _save(tmp_path, pki)
    store.set_enabled(str(tmp_path), e["id"], False)
    e2 = _save(tmp_path, pki, entry_id=e["id"], config_text=CONFIG.format(port=4244))
    assert e2["id"] == e["id"] and e2["tun_dev"] == e["tun_dev"] and e2["enabled"] is False
    assert store.listen_port_of(e2["config_path"]) == 4244
    assert len(store.list_entries(str(tmp_path))) == 1


def test_remove(tmp_path, pki):
    e = _save(tmp_path, pki)
    assert store.remove(str(tmp_path), e["id"]) == e["id"]
    assert store.list_entries(str(tmp_path)) == []
    with pytest.raises(store.StoreError):
        store.remove(str(tmp_path), e["id"])


def test_cert_details_reads_unsafe_networks(pki):
    d = cert_details(pki["router_crt"], NEBULA_CERT)
    assert d["name"] == "router"
    assert set(d["unsafe_networks"]) == {"192.168.56.0/24", "0.0.0.0/0"}
    assert cert_details("not a cert", NEBULA_CERT) == {}


def test_replace_without_pems_keeps_the_saved_ones(tmp_path, pki):
    e = _save(tmp_path, pki)
    e2 = _save(tmp_path, pki, entry_id=e["id"], config_text=CONFIG.format(port=4245), ca=None, cert=None, key=None)
    data = yaml.safe_load(open(e2["config_path"]))
    assert data["pki"]["key"].strip() == pki["router_key"].strip()
    assert data["listen"]["port"] == 4245
    # A new config (no id) still has to bring its own.
    with pytest.raises(store.StoreError, match="points to a file"):
        _save(tmp_path, pki, name="new", ca=None, cert=None, key=None)


def test_control_socket_gets_a_per_network_path_unless_set(tmp_path, pki):
    e = _save(tmp_path, pki, control_socket_dir="/var/run/nebula")
    data = yaml.safe_load(open(e["config_path"]))
    assert data["local_api"]["control"]["socket"] == f"/var/run/nebula/{e['tun_dev']}.ctl.sock"
    own = CONFIG.format(port=4260) + "local_api:\n  control:\n    socket: /tmp/mine.sock\n"
    e2 = _save(tmp_path, pki, name="own", config_text=own, control_socket_dir="/var/run/nebula")
    assert yaml.safe_load(open(e2["config_path"]))["local_api"]["control"]["socket"] == "/tmp/mine.sock"
    # Without control_socket_dir nothing is added (callers that don't need it).
    e3 = _save(tmp_path, pki, name="none", config_text=CONFIG.format(port=4261))
    assert "local_api" not in yaml.safe_load(open(e3["config_path"]))
