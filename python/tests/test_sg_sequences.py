"""Exercise the real SG request parser and provider at the mocked HTTP boundary."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from pyvider.exceptions import ResourceError
from requests.exceptions import ConnectionError, ReadTimeout
from tplinkrouterc6u import SessionExpired, TplinkRouterSG
from tplinkrouterc6u.common.exception import ClientError

from tplink_py import TPLinkProvider
from tplink_py.dhcp_reservation import DHCPConfig, DHCPReservation, DHCPState
from tplink_py.inventory import read_router
from tplink_py.settings import ClientConfig, Isolation, Switch, VPNClient


EXPIRED = {"success": False, "errorcode": "timeout", "detail": "private response"}
ROW = {"mac": "02-00-00-00-00-01", "ip": "192.168.0.20", "enable": "on", "comment": "old"}


def ok(data):
    return {"success": True, "data": data}


@pytest.fixture(params=["plain", "encrypted"])
def sg(request):
    client = TPLinkProvider()
    router = client.router = TplinkRouterSG("http://mock.invalid", "unused")
    client._authenticated = router._logged = True
    router._plain_body = request.param == "plain"
    router._stok = router._sysauth = "mock"
    router.authorize = Mock()
    router._aes_encrypt = Mock(return_value="encrypted")
    router._build_request_signature = Mock(return_value="signature")
    router._aes_decrypt = Mock(side_effect=lambda data: data)
    router.request = Mock(wraps=router.request)

    def respond(payload):
        if isinstance(payload, Exception):
            return payload
        outer = payload if router._plain_body else {"data": json.dumps(payload)}
        response = Mock(text=json.dumps(outer))
        response.json.return_value = outer
        return response

    with patch("tplinkrouterc6u.client.sg.post") as post, \
            patch("tplink_py.dhcp_reservation.provider", return_value=client), \
            patch("tplink_py.settings.provider", return_value=client):
        def replies(*sequence):
            post.side_effect = [respond(item) for item in sequence]
        yield client, replies


def update():
    ctx = SimpleNamespace(
        state=DHCPState(ROW["mac"], ROW["ip"], "old", True, id=ROW["mac"]),
        config=DHCPConfig(ROW["mac"], ROW["ip"], "office", True))
    return asyncio.run(DHCPReservation()._update_apply(ctx))


def test_expired_preflight_rechecks_for_drift(sg):
    client, replies = sg
    replies(EXPIRED, ok([dict(ROW, ip="192.168.0.99")]))
    with pytest.raises(ResourceError, match="Refresh and replan"):
        update()
    client.router.authorize.assert_called_once()
    assert [c.args[1] for c in client.router.request.call_args_list] == ["operation=load"] * 2


@pytest.mark.parametrize("outcome,renewals", [
    pytest.param([ReadTimeout("private response")], 0, id="lost-reply"),
    pytest.param([EXPIRED], 1, id="expired-write"),
    pytest.param([ok({}), EXPIRED], 1, id="expired-client-readback"),
])
def test_committed_reservation_is_never_replayed(sg, outcome, renewals):
    client, replies = sg
    # A successful update includes the library's own verification read.
    # Even if its reply is lost, the next refresh sees the committed row.
    replies(ok([ROW]), ok([ROW]), *outcome, ok([dict(ROW, comment="office")]))
    with pytest.raises(RuntimeError, match="Refresh before retrying") as caught:
        update()
    assert "private response" not in str(caught.value)
    client.router.authorize.assert_not_called()
    fresh = asyncio.run(DHCPReservation().import_state(None, ROW["mac"]))
    assert fresh.hostname == "office"
    assert client.router.authorize.call_count == renewals
    assert sum("operation=update" in c.args[1] for c in client.router.request.call_args_list) == 1


def test_expiry_during_provider_verification_retries_only_the_read(sg):
    client, replies = sg
    stored = ok([dict(ROW, comment="office")])
    replies(ok([ROW]), ok([ROW]), ok({}), stored, EXPIRED, stored)
    state, _ = update()
    assert state.hostname == "office"
    client.router.authorize.assert_called_once()
    assert sum("operation=update" in c.args[1] for c in client.router.request.call_args_list) == 1


@pytest.mark.parametrize("failure", [
    {"success": False, "errorcode": "other", "detail": "private response"},
    ReadTimeout("private response"),
])
def test_failed_reservation_read_is_redacted(sg, failure):
    client, replies = sg
    replies(failure)
    with pytest.raises(RuntimeError, match="get_ipv4_reservations failed") as caught:
        asyncio.run(DHCPReservation().import_state(None, ROW["mac"]))
    assert "private response" not in str(caught.value)
    assert caught.value.__context__ is None
    client.router.authorize.assert_not_called()


def test_client_error_hides_response_without_reauthenticating(sg):
    client, replies = sg
    replies({"success": False, "errorcode": "other", "detail": "private response"})
    with pytest.raises(ClientError) as caught:
        asyncio.run(client.call("get_firmware"))
    assert "private response" not in str(caught.value)
    assert caught.value.__context__ is None
    client.router.authorize.assert_not_called()


@pytest.mark.parametrize("operation", ["get_firmware", "get_ipv4_port_forwards", "logout", "inventory"])
def test_transport_failure_drops_session_url(sg, operation):
    client, _ = sg
    router = client.router

    def fail(url, **kwargs):
        assert ";stok=mock/" in url
        raise ConnectionError(f"Request failed for {url}")

    with patch("tplinkrouterc6u.client.sg.post", side_effect=fail) as post, pytest.raises(ClientError) as caught:
        if operation == "inventory":
            with patch("tplink_py.inventory.TplinkRouterSG", return_value=router):
                read_router("http://mock.invalid", "unused", 10)
        elif operation == "logout":
            asyncio.run(client.close())
        else:
            asyncio.run(client.call(operation))
    assert "stok" not in str(caught.value)
    assert caught.value.__context__ is None
    # Inventory makes a second request for logout in its finally block.
    assert post.call_count == (2 if operation == "inventory" else 1)
    assert router.authorize.call_count == (1 if operation == "inventory" else 0)


def test_repeated_expiry_hides_response(sg):
    client, replies = sg
    replies(EXPIRED, EXPIRED)
    with pytest.raises(SessionExpired) as caught:
        asyncio.run(client.call("get_ipv4_reservations"))
    assert "private response" not in str(caught.value)
    assert caught.value.__context__ is None
    client.router.authorize.assert_called_once()
    assert not client._authenticated


def test_isolation_read_renews_expired_session(sg):
    # Upstream reports expiry even when the form uses ignore_errors=True.
    client, replies = sg
    replies(EXPIRED, ok({"enable": True}), ok([]))
    state = asyncio.run(Isolation().import_state(None, "router"))
    assert state.enabled is True
    client.router.authorize.assert_called_once()


def test_isolation_write_expiry_during_internal_readback(sg):
    client, replies = sg
    replies(ok({"enable": False}), ok([]), ok({}), EXPIRED)
    ctx = SimpleNamespace(state=Switch(False), config=Switch(True))
    with pytest.raises(RuntimeError, match="Refresh before retrying"):
        asyncio.run(Isolation()._update_apply(ctx))
    assert not client._authenticated
    client.router.authorize.assert_not_called()
    assert sum("operation=write" in c.args[1] for c in client.router.request.call_args_list) == 1


def test_vpn_profile_change_during_renewal_stops_before_write(sg):
    client, replies = sg

    def profiles(active):
        return ok([{"key": key, "type": "openvpn", "enable": "on" if key == active else "off"}
                   for key in ("one", "two", "three")])

    enabled = ok({"enable": "on"})
    # The target still exists, but a different profile became active while
    # the provider was checking prerequisites for the planned switch.
    replies(enabled, profiles("one"), ok([]), EXPIRED,
            enabled, profiles("three"), ok([]),
            profiles("three"), ok({}), enabled, profiles("two"), ok([]))
    ctx = SimpleNamespace(state=ClientConfig(True, "one"), config=ClientConfig(True, "two"))
    with pytest.raises(ResourceError, match="Refresh and replan"):
        asyncio.run(VPNClient()._update_apply(ctx))
    client.router.authorize.assert_called_once()
    assert all(c.args[1] in ("operation=read", "operation=load")
               for c in client.router.request.call_args_list)
