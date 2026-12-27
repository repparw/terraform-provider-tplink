"""Mock-only checks. Never connects to a live router."""
import asyncio
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch

import pytest
from pyvider.exceptions import ResourceError
from tplinkrouterc6u import SessionExpired

from tplink_py.common import matching_forward
from tplink_py.port_forward import (
    PortForward, PortForwardConfig, state_from_rule, verified_forward,
)
from tplink_py.firmware import Firmware
from tplink_py import TPLinkProvider


def test_duplicate_names_fail_closed():
    rows = [Obj(name="dup"), Obj(name="dup")]
    try:
        matching_forward(rows, "dup")
    except RuntimeError as error:
        assert "duplicate" in str(error)
    else:
        raise AssertionError("ambiguous name was accepted")


def test_verify_every_field_after_create():
    rule = Obj(name="web", ipaddr="192.168.0.9",
               external_port="443", internal_port="8443",
               protocol="TCP", enabled=False)
    cfg = PortForwardConfig(
        "web", "192.168.0.9", "443", "8443", "tcp", False)
    call = AsyncMock(return_value=[rule])
    got = asyncio.run(verified_forward(call, "web", cfg))
    assert got.id == "web"
    assert got.enabled is False
    call.assert_awaited_once_with("get_ipv4_port_forwards")


def test_mismatch_rejected():
    rule = Obj(name="web", ipaddr="192.168.0.9",
               external_port="443", internal_port="8443",
               protocol="TCP", enabled=True)
    cfg = PortForwardConfig(
        "web", "192.168.0.9", "443", "8443", "TCP", False)
    with pytest.raises(RuntimeError, match="different"):
        asyncio.run(verified_forward(AsyncMock(return_value=[rule]), "web", cfg))


def test_update_preserves_identity():
    resource = PortForward()
    cfg = PortForwardConfig(
        "web", "192.168.0.9", "443", "8443", "TCP", True)
    state = Obj(name="different")
    ctx = Obj(config=cfg, state=state)
    try:
        asyncio.run(resource._update_apply(ctx))
    except RuntimeError as error:
        assert "replacement" in str(error)
    else:
        raise AssertionError("identity changed in place")


def test_components_are_instantiable():
    assert isinstance(PortForward(), PortForward)
    assert isinstance(Firmware(), Firmware)


def test_provider_schema_includes_router_config():
    # Normally done by Pyvider's CLI discovery; unit tests call setup()
    # directly, so register the discovered capability explicitly.
    from pyvider.hub import hub
    from tplink_py.capability import RouterCapability

    hub.register("capability", "tplink_router", RouterCapability)
    instance = TPLinkProvider()
    asyncio.run(instance.setup())
    names = instance.schema.block.attributes.keys()
    assert {"host", "username", "password", "tls_skip_verify",
            "timeout_seconds"} <= set(names)


@pytest.fixture
def forward():
    rule = Obj(name="web", ipaddr="192.168.0.9", external_port="443",
               internal_port="8443", protocol="TCP", enabled=True)
    ctx = Obj(state=state_from_rule(rule, configured_protocol="tcp"),
              config=PortForwardConfig("web", rule.ipaddr, "443", "8080", "tcp", True))
    client = TPLinkProvider()
    client.router = Mock()
    client._authenticated = True
    client.router.get_ipv4_port_forwards.return_value = [rule]
    with patch("tplink_py.port_forward.provider", return_value=client):
        yield ctx, rule, client.router


def test_duplicate_port_forward_update_fails_before_write(forward):
    ctx, rule, router = forward
    router.get_ipv4_port_forwards.return_value = [rule, rule]
    with pytest.raises(RuntimeError, match="duplicate"):
        asyncio.run(PortForward()._update_apply(ctx))
    router.update_ipv4_port_forward.assert_not_called()


@pytest.mark.parametrize("operation", ["_update_apply", "_delete_apply"])
@pytest.mark.parametrize("change", [
    {"ipaddr": "192.168.0.99"}, {"external_port": "444"}, {"internal_port": "9090"},
    {"protocol": "UDP"}, {"enabled": False},
])
def test_forward_refuses_stale_plan(forward, operation, change):
    ctx, rule, router = forward
    vars(rule).update(change)
    with pytest.raises(ResourceError, match="Refresh and replan"):
        asyncio.run(getattr(PortForward(), operation)(ctx))
    router.update_ipv4_port_forward.assert_not_called()
    router.delete_ipv4_port_forward.assert_not_called()


def test_missing_forward_blocks_update_but_delete_is_idempotent(forward):
    ctx, _, router = forward
    router.get_ipv4_port_forwards.return_value = []
    with pytest.raises(ResourceError, match="Refresh and replan"):
        asyncio.run(PortForward()._update_apply(ctx))
    asyncio.run(PortForward()._delete_apply(ctx))
    router.update_ipv4_port_forward.assert_not_called()
    router.delete_ipv4_port_forward.assert_not_called()


@pytest.mark.parametrize("operation,method", [
    ("_create_apply", "add_ipv4_port_forward"),
    ("_update_apply", "update_ipv4_port_forward"),
    ("_delete_apply", "delete_ipv4_port_forward"),
])
@pytest.mark.parametrize("error", [TimeoutError, SessionExpired])
def test_forward_write_is_not_replayed(forward, operation, method, error):
    ctx, _, router = forward
    if operation == "_create_apply":
        ctx.state = None
        router.get_ipv4_port_forwards.return_value = []
    write = getattr(router, method)
    write.side_effect = error("private response")
    with pytest.raises(RuntimeError, match="Refresh before retrying") as exc:
        asyncio.run(getattr(PortForward(), operation)(ctx))
    assert "private response" not in str(exc.value)
    write.assert_called_once()
    router.authorize.assert_not_called()


def test_forward_readback_can_renew_session_without_replaying_update(forward):
    ctx, rule, router = forward
    updated = Obj(**(vars(rule) | {"internal_port": ctx.config.internal_port}))
    router.get_ipv4_port_forwards.side_effect = [[rule], SessionExpired("expired"), [updated]]
    state, _ = asyncio.run(PortForward()._update_apply(ctx))
    assert state.protocol == "tcp" and state.internal_port == "8080"
    router.update_ipv4_port_forward.assert_called_once()
    router.authorize.assert_called_once()
