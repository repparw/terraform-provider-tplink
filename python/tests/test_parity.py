"""No network access: resource lifecycle, import and data-source projections."""
import asyncio
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch
from tplink_py.dhcp_reservation import (
    DHCPReservation, DHCPConfig, verified_reservation, normalized_mac,
)
from tplink_py.port_forward import PortForward, verified_forward
from tplink_py.data_sources import Router, Devices, Reservations, Forwards


def run(coro):
    return asyncio.run(coro)


def test_dhcp_normalizes_and_imports():
    r = Obj(macaddr="AA-BB-CC-DD-EE-FF", ipaddr="192.168.0.20",
            hostname="printer", enabled=True)
    fake = Obj(call=AsyncMock(return_value=[r]))
    with patch("tplink_py.dhcp_reservation.provider", return_value=fake):
        state = run(DHCPReservation().import_state(None, "aa:bb:cc:dd:ee:ff"))
        assert state.id == normalized_mac("aa:bb:cc:dd:ee:ff")
        assert state.mac == state.id
        assert state.ip == "192.168.0.20"
        assert state.hostname == "printer"


def test_dhcp_known_fields_verified():
    row = Obj(macaddr="AA-BB-CC-DD-EE-FF", ipaddr="192.168.0.20",
              hostname="actual", enabled=True)
    desired = DHCPConfig("AA-BB-CC-DD-EE-FF", "192.168.0.20", "desired", True)
    fake = Obj(call=AsyncMock(return_value=[row]))
    with patch("tplink_py.dhcp_reservation.provider", return_value=fake):
        try:
            run(verified_reservation(desired.mac, desired))
        except RuntimeError as err:
            assert "different" in str(err)
        else:
            raise AssertionError("mismatch accepted")


def test_dhcp_in_place_update():
    row = Obj(macaddr="AA-BB-CC-DD-EE-FF", ipaddr="192.168.0.21",
              hostname="updated", enabled=False)
    fake = Obj(call=AsyncMock(return_value=[row]))
    plan = DHCPConfig("aa:bb:cc:dd:ee:ff", "192.168.0.21", "updated", False)
    old = Obj(mac="AA-BB-CC-DD-EE-FF")
    with patch("tplink_py.dhcp_reservation.provider", return_value=fake):
        state, private = run(DHCPReservation()._update_apply(
            Obj(config=plan, state=old)))
    assert state.ip == plan.ip
    assert state.mac == plan.mac
    assert private is None
    assert fake.call.await_args_list[0].args[0] == "update_ipv4_reservation"
    assert fake.call.await_args_list[0].kwargs == {
        "ipaddr": plan.ip, "comment": plan.hostname, "enable": False
    }


def test_dhcp_change_of_identity_fails_before_write():
    plan = DHCPConfig("BB-BB-CC-DD-EE-FF", "192.168.0.21")
    ctx = Obj(config=plan, state=Obj(mac="AA-BB-CC-DD-EE-FF"))
    fake = Obj(call=AsyncMock())
    with patch("tplink_py.dhcp_reservation.provider", return_value=fake):
        try:
            run(DHCPReservation()._update_apply(ctx))
        except RuntimeError as err:
            assert "required" in str(err)
        else:
            raise AssertionError("MAC changes allowed without replacement")
    fake.call.assert_not_called()


def test_import_missing_forward_refused():
    fake = Obj(call=AsyncMock(return_value=[]))
    with patch("tplink_py.port_forward.provider", return_value=fake):
        try:
            run(PortForward().import_state(None, "nonexistent"))
        except RuntimeError as err:
            assert "does not exist" in str(err)
        else:
            raise AssertionError("phantom import accepted")


def test_router_data_projection():
    status = Obj(conn_type="dhcp", wan_ipv4_addr="192.0.2.2",
                 wan_ipv4_gateway="192.0.2.1", wan_macaddr="aa",
                 wan_ipv4_uptime=12, lan_ipv4_addr="192.168.0.1",
                 lan_macaddr="bb", cpu_usage=.2, mem_usage=.3,
                 clients_total=5, wired_total=1, wifi_clients_total=2,
                 guest_clients_total=1, iot_clients_total=1)
    ipv4 = Obj(lan_ipv4_dhcp_enable=True, wan_ipv4_netmask="255.255.0.0",
               lan_ipv4_netmask="255.255.255.0", wan_ipv4_pridns="192.0.2.3", wan_ipv4_snddns=None)
    fake = Obj(call=AsyncMock(side_effect=[status, ipv4]))
    with patch("tplink_py.data_sources.provider", return_value=fake):
        st = run(Router().read(None))
    assert st.primary_dns == "192.0.2.3" and st.secondary_dns is None
    assert st.lan_netmask == "255.255.255.0" and st.wan_netmask == "255.255.0.0"
    assert st.lan_dhcp_enabled
    assert st.iot_wireless_total == 1
    assert st.wan_ip == "192.0.2.2"


def test_nested_data_sources_have_matching_keys():
    for cls, names in ((Devices, {"devices"}), (Reservations, {"max_rules", "reservations"}),
                       (Forwards, {"rules"})):
        schema = cls.get_schema().block.attributes
        assert all(attr.computed for attr in schema.values())
        assert schema.keys() == names


def test_replacement_flags_set():
    assert not DHCPReservation.get_schema().block.attributes["mac"].requires_replace
    assert PortForward.get_schema().block.attributes["name"].requires_replace


def test_no_login_on_configuration():
    from tplink_py import TPLinkProvider
    fake = Obj(authorize=lambda: None)
    with patch("tplink_py.TplinkRouterSG", return_value=fake):
        inst = TPLinkProvider()
        run(inst.configure(Obj(
            host="http://router", username="admin",
            password="secret", tls_skip_verify=False, timeout_seconds=30,
            password_key_pin=None, auth_key_pin=None)))
    assert not inst._authenticated

def test_port_protocol_case_preserved():
    from tplink_py.port_forward import state_from_rule
    rule = Obj(name="web", ipaddr="192.168.0.8", external_port="443",
               internal_port="8443", protocol="TCP", enabled=True)
    state = state_from_rule(rule, configured_protocol="tcp")
    assert state.protocol == "tcp"


def test_port_enabled_default_and_go_provider_config_fields():
    from tplink_py.port_forward import PortForward
    field = PortForward.get_schema().block.attributes["enabled"]
    assert field.optional and field.computed
    from tplink_py.capability import RouterCapability
    config = RouterCapability.get_schema_contribution()
    assert "tls_skip_verify" in config
    assert "timeout_seconds" in config


def test_mac_replacement_only_when_normalized_identity_changes():
    resource = DHCPReservation()
    required = []
    old = Obj(mac="AA-BB-CC-DD-EE-FF")
    for mac, should_replace in [
        ("aa:bb:cc:dd:ee:ff", False),
        ("AA-BB-CC-DD-EE-00", True),
    ]:
        required.clear()
        ctx = Obj(state=old, config=Obj(mac=mac),
                  require_replace=required.append)
        run(resource._update(ctx, {}))
        assert bool(required) is should_replace
        if should_replace:
            assert required == ["mac"]


def test_mac_spelling_only_update_does_not_write_router():
    resource = DHCPReservation()
    old = Obj(mac="AA-BB-CC-DD-EE-FF", ip="192.168.0.20",
              hostname="printer", enabled=True)
    cfg = DHCPConfig("aa:bb:cc:dd:ee:ff", old.ip, old.hostname, old.enabled)
    fake = Obj(call=AsyncMock())
    with patch("tplink_py.dhcp_reservation.provider", return_value=fake):
        new, private = run(resource._update_apply(Obj(config=cfg, state=old)))
    assert new.mac == cfg.mac and new.id == normalized_mac(cfg.mac)
    assert private is None
    fake.call.assert_not_called()


def test_provider_exposes_both_rsa_key_pins():
    from tplink_py.capability import RouterCapability
    conf = RouterCapability.get_schema_contribution()
    assert "password_key_pin" in conf
    assert "auth_key_pin" in conf
    assert conf["password_key_pin"].optional
    assert conf["auth_key_pin"].optional


def test_pins_fail_closed_when_pinned_library_lacks_support():
    from tplink_py import TPLinkProvider

    class OldSG:
        calls = 0

        def __init__(self, host, password, username="admin",
                     verify_ssl=True, timeout=30):
            type(self).calls += 1

    cfg = Obj(host="http://router", username="admin", password="secret",
              tls_skip_verify=False, timeout_seconds=30,
              password_key_pin="aa" * 32, auth_key_pin=None)
    with patch("tplink_py.TplinkRouterSG", OldSG):
        with __import__("pytest").raises(RuntimeError, match="will not disable"):
            run(TPLinkProvider().configure(cfg))
    assert OldSG.calls == 0  # no construction or login


def test_pins_forwarded_without_login_when_library_supports_them():
    from tplink_py import TPLinkProvider
    captured = {}

    class PinnedSG:
        def __init__(self, host, password, username="admin",
                     verify_ssl=True, timeout=30,
                     password_key_pin=None, auth_key_pin=None):
            captured.update(password_key_pin=password_key_pin,
                            auth_key_pin=auth_key_pin)

        def authorize(self):
            raise AssertionError("configure must never log in")

    cfg = Obj(host="http://router", username="admin", password="secret",
              tls_skip_verify=False, timeout_seconds=30,
              password_key_pin="aa" * 32, auth_key_pin="bb" * 32)
    with patch("tplink_py.TplinkRouterSG", PinnedSG):
        instance = TPLinkProvider()
        run(instance.configure(cfg))
    assert captured == {
        "password_key_pin": "aa" * 32,
        "auth_key_pin": "bb" * 32,
    }
    assert not instance._authenticated


def test_installed_fork_supports_both_real_pin_parameters():
    import inspect
    from tplinkrouterc6u import TplinkRouterSG
    params = inspect.signature(TplinkRouterSG.__init__).parameters
    assert {"password_key_pin", "auth_key_pin"} <= set(params)
    # The pinned implementation must verify both keys before posting login.
    assert hasattr(TplinkRouterSG, "_verify_key_pin")


def test_provider_blocks_substituted_password_key_without_login():
    from Crypto.PublicKey import RSA
    from unittest.mock import Mock
    from tplink_py import TPLinkProvider

    key = RSA.generate(1024)
    response = Mock()
    response.json.return_value = {
        "data": {"password": [format(key.n, "x"), format(key.e, "x")]}
    }
    cfg = Obj(host="http://router.invalid", username="admin",
              password="secret", tls_skip_verify=False, timeout_seconds=30,
              password_key_pin="00" * 32, auth_key_pin=None)
    with patch("tplinkrouterc6u.client.sg.post", return_value=response) as post:
        provider = TPLinkProvider()
        run(provider.configure(cfg))
        with __import__("pytest").raises(Exception, match="pin mismatch"):
            run(provider.call("get_firmware"))
    assert post.call_count == 1
    assert "form=keys" in post.call_args.args[0]
