import pytest
import yaml

from conftest import NEBULA, NEBULA_CERT, needs_nebula
from ncstandalone import store
from ncstandalone.form import config_from_form, normalize_form

FORM = {
    "lighthouses": [{"ip": "10.77.0.1", "addresses": "203.0.113.10:4242, lh.example.com:4242"}],
    "am_lighthouse": False,
    "listen_port": "0",
    "punchy": True,
    "unsafe_routes": [{"route": "192.168.20.0/24", "via": "10.77.0.5"}, {"route": "", "via": ""}],
    "inbound": [
        {"port": "any", "proto": "icmp", "kind": "any", "value": "", "local_cidr": ""},
        {"port": "80", "proto": "tcp", "kind": "group", "value": "admins", "local_cidr": "192.168.56.0/24"},
        {"port": "8000-8100", "proto": "udp", "kind": "cidr", "value": "10.77.0.9", "local_cidr": ""},
    ],
}


def test_config_from_form():
    c = config_from_form(FORM)
    assert c["static_host_map"] == {"10.77.0.1": ["203.0.113.10:4242", "lh.example.com:4242"]}
    assert c["lighthouse"]["hosts"] == ["10.77.0.1"] and c["lighthouse"]["am_lighthouse"] is False
    assert c["tun"]["unsafe_routes"] == [{"route": "192.168.20.0/24", "via": "10.77.0.5"}]   # blank row dropped
    assert c["firewall"]["inbound"] == [
        {"port": "any", "proto": "icmp", "host": "any"},
        {"port": 80, "proto": "tcp", "group": "admins", "local_cidr": "192.168.56.0/24"},
        {"port": "8000-8100", "proto": "udp", "cidr": "10.77.0.9/32"},
    ]
    assert c["firewall"]["outbound"] == [{"port": "any", "proto": "any", "host": "any"}]


def test_lighthouse_lists_no_lighthouses():
    c = config_from_form({**FORM, "am_lighthouse": True, "listen_port": 4242})
    assert c["lighthouse"] == {"am_lighthouse": True, "interval": 60, "hosts": []}
    assert c["listen"]["port"] == 4242


@pytest.mark.parametrize("change, message", [
    ({"lighthouses": []}, "at least one lighthouse"),
    ({"lighthouses": [{"ip": "10.77.0.1", "addresses": ""}]}, "public address"),
    ({"lighthouses": [{"ip": "nope", "addresses": "1.2.3.4:4242"}]}, "not an IP"),
    ({"lighthouses": [{"ip": "10.77.0.1", "addresses": "1.2.3.4"}]}, "host:port"),
    ({"lighthouses": [{"ip": "10.77.0.1", "addresses": "bad host:4242"}]}, "host:port"),
    ({"listen_port": "70000"}, "between 0 and 65535"),
    ({"unsafe_routes": [{"route": "192.168.20.0/24", "via": ""}]}, "not an IP"),
    ({"inbound": [{"port": "http", "proto": "tcp", "kind": "any"}]}, "use any"),
    ({"inbound": [{"port": "90-80", "proto": "tcp", "kind": "any"}]}, "out of range"),
    ({"inbound": [{"port": "any", "proto": "gre", "kind": "any"}]}, "protocol"),
    ({"inbound": [{"port": "any", "proto": "any", "kind": "group", "value": "a b"}]}, "group name"),
])
def test_invalid_forms(change, message):
    with pytest.raises(store.StoreError, match=message):
        normalize_form({**FORM, **change})


@needs_nebula
def test_saved_form_config_passes_nebula_test_and_form_is_kept(tmp_path, pki):
    e = store.save(str(tmp_path), name="formed", config_text="", nebula=NEBULA, nebula_cert=NEBULA_CERT,
                   ca=pki["ca"], cert=pki["router_crt"], key=pki["router_key"], form=FORM)
    data = yaml.safe_load(open(e["config_path"]))
    assert data["tun"]["dev"] == e["tun_dev"]
    assert data["firewall"]["inbound"][1]["group"] == "admins"
    assert e["form"]["inbound"][1]["port"] == 80
    assert "key" not in str(e["form"]).lower()        # no keys in meta.json
    # Editing: replace from the form without PEMs keeps them.
    e2 = store.save(str(tmp_path), name="formed", config_text="", nebula=NEBULA, nebula_cert=NEBULA_CERT,
                    entry_id=e["id"], form={**FORM, "listen_port": 4300})
    assert yaml.safe_load(open(e2["config_path"]))["listen"]["port"] == 4300
    # Switching to a pasted config drops the stored form.
    pasted = open(e2["config_path"]).read()
    e3 = store.save(str(tmp_path), name="formed", config_text=pasted, nebula=NEBULA, nebula_cert=NEBULA_CERT,
                    entry_id=e["id"])
    assert e3["form"] is None
