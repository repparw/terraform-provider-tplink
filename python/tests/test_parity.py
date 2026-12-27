"""No network access: resource lifecycle, import and data-source projections."""
import asyncio
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch

import pytest
from pyvider.exceptions import ResourceError
from tplinkrouterc6u import SessionExpired

from tplink_py import TPLinkProvider
from tplink_py.dhcp_reservation import (
    DHCPReservation, DHCPConfig, verified_reservation, normalized_mac, state_from_reservation,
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
    with pytest.raises(RuntimeError, match="different"):
        run(verified_reservation(AsyncMock(return_value=[row]), desired.mac, desired))


@pytest.mark.parametrize("operation", ["_update_apply", "_delete_apply"])
@pytest.mark.parametrize("change", [{"ipaddr": "192.168.0.99"}, {"hostname": "new"}, {"enabled": False}])
def test_dhcp_refuses_stale_plan(operation, change):
    row = Obj(macaddr="AA-BB-CC-DD-EE-FF", ipaddr="192.168.0.20",
              hostname="printer", enabled=True)
    old = state_from_reservation(row)
    changed = Obj(**(vars(row) | change))
    call = AsyncMock(return_value=[changed])
    fake = Obj(lock=asyncio.Lock(), call_locked=call)
    plan = DHCPConfig(old.mac, "192.168.0.21", "office")
    with patch("tplink_py.dhcp_reservation.provider", return_value=fake):
        with pytest.raises(ResourceError, match="Refresh and replan"):
            run(getattr(DHCPReservation(), operation)(Obj(config=plan, state=old)))
    call.assert_awaited_once_with("get_ipv4_reservations")


def test_missing_reservation_blocks_update_but_delete_is_idempotent():
    old = state_from_reservation(Obj(macaddr="AA-BB-CC-DD-EE-FF", ipaddr="192.168.0.20",
                                     hostname="printer", enabled=True))
    ctx = Obj(config=DHCPConfig(old.mac, "192.168.0.21"), state=old)
    fake = Obj(lock=asyncio.Lock(), call_locked=AsyncMock(side_effect=[[], []]))
    with patch("tplink_py.dhcp_reservation.provider", return_value=fake):
        with pytest.raises(ResourceError, match="Refresh and replan"):
            run(DHCPReservation()._update_apply(ctx))
        run(DHCPReservation()._delete_apply(ctx))
    assert [c.args[0] for c in fake.call_locked.await_args_list] == ["get_ipv4_reservations"] * 2


@pytest.mark.parametrize("operation,method", [
    ("_create_apply", "add_ipv4_reservation"),
    ("_update_apply", "update_ipv4_reservation"),
    ("_delete_apply", "delete_ipv4_reservation"),
])
@pytest.mark.parametrize("error", [TimeoutError, SessionExpired])
def test_dhcp_write_is_not_replayed(operation, method, error):
    row = Obj(macaddr="AA-BB-CC-DD-EE-FF", ipaddr="192.168.0.20",
              hostname="printer", enabled=True)
    client = TPLinkProvider()
    client.router = Mock()
    client._authenticated = True
    client.router.get_ipv4_reservations.return_value = [] if operation == "_create_apply" else [row]
    write = getattr(client.router, method)
    write.side_effect = error("private response")
    ctx = Obj(config=DHCPConfig(row.macaddr, "192.168.0.21"), state=state_from_reservation(row))
    with patch("tplink_py.dhcp_reservation.provider", return_value=client):
        with pytest.raises(RuntimeError, match="Refresh before retrying") as exc:
            run(getattr(DHCPReservation(), operation)(ctx))
    assert "private response" not in str(exc.value)
    write.assert_called_once()
    client.router.authorize.assert_not_called()


def test_dhcp_in_place_update():
    row = Obj(macaddr="AA-BB-CC-DD-EE-FF", ipaddr="192.168.0.21",
              hostname="updated", enabled=False)
    previous = Obj(macaddr=row.macaddr, ipaddr="192.168.0.20",
                   hostname="printer", enabled=True)
    call = AsyncMock(side_effect=[[previous], None, [row]])
    fake = Obj(lock=asyncio.Lock(), call_locked=call)
    plan = DHCPConfig("aa:bb:cc:dd:ee:ff", "192.168.0.21", "updated", False)
    old = state_from_reservation(previous)
    with patch("tplink_py.dhcp_reservation.provider", return_value=fake):
        state, private = run(DHCPReservation()._update_apply(
            Obj(config=plan, state=old)))
    assert state.ip == plan.ip
    assert state.mac == plan.mac
    assert private is None
    assert call.await_args_list[1].args[0] == "update_ipv4_reservation"
    assert call.await_args_list[1].kwargs == {
        "ipaddr": plan.ip, "comment": plan.hostname, "enable": False, "retry_session": False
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
            password="secret", tls_skip_verify=False, timeout_seconds=30)))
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
    assert {"password_key_pin", "auth_key_pin"}.isdisjoint(config)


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
