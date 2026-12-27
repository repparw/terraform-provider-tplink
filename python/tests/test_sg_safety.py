"""Exercise the pinned router parsers with offline form responses."""
import asyncio
import json
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

import pytest
from tplinkrouterc6u import SessionExpired, TplinkRouterSG

from tplink_py import TPLinkProvider
from tplink_py.observations import MeshClients, Nodes, VPNServerData
from tplink_py.settings import (
    AccessControl, Block, BlockedDevice, DHCPServer, Isolation, ServerConfig, Switch, VPNClient, VPNServer,
)


@pytest.fixture
def client():
    instance = TPLinkProvider()
    instance.router = TplinkRouterSG("http://mock.invalid", "unused")
    instance._authenticated = True
    instance.router.request = Mock()
    with patch("tplink_py.settings.provider", return_value=instance), \
            patch("tplink_py.observations.provider", return_value=instance):
        yield instance


@pytest.mark.parametrize("resource", [DHCPServer, AccessControl, VPNClient])
def test_empty_status_cannot_be_imported(client, resource):
    client.router.request.return_value = {}
    with pytest.raises(RuntimeError):
        asyncio.run(resource().import_state(None, "router"))


def test_failed_initial_mesh_probes_are_shared_across_data_sources(client):
    client.router.request.side_effect = TimeoutError()
    assert not asyncio.run(Nodes().read(None)).nodes
    assert not asyncio.run(MeshClients().read(None)).access_points
    assert client.router.request.call_count == 2


def test_session_expiry_retries_the_initial_mesh_probe(client):
    node = {"mac": "02-00-00-00-00-01", "role": "main_router"}
    client.router.authorize = Mock()
    client.router.request.side_effect = [SessionExpired(), [node]]
    assert asyncio.run(Nodes().read(None)).nodes[0].mac == node["mac"]
    client.router.authorize.assert_called_once()
    first, second = client.router.request.call_args_list
    assert first == second


def test_mesh_timeout_after_success_does_not_disable_discovery(client):
    node = {"mac": "02-00-00-00-00-01", "name": "router", "role": "main_router"}
    client.router.request.side_effect = [[], TimeoutError(), [node], [node], {"mesh_nclient_list": []}]
    assert not asyncio.run(Nodes().read(None)).nodes
    with pytest.raises(RuntimeError, match="get_mesh_nodes"):
        asyncio.run(Nodes().read(None))
    assert asyncio.run(Nodes().read(None)).nodes[0].mac == node["mac"]
    assert asyncio.run(MeshClients().read(None)).access_points[0].ap_mac == node["mac"]


def test_destroy_reports_collateral_blacklist_removal(client):
    target = {"mac": "02-00-00-00-00-01"}
    rows = [target, {"mac": "02-00-00-00-00-02"}]
    client.router.request.side_effect = [rows, rows, {}, []]
    with pytest.raises(RuntimeError, match="Inspect all entries"):
        asyncio.run(BlockedDevice()._delete_apply(Obj(state=Block(target["mac"]))))
    writes = [c for c in client.router.request.call_args_list if "operation=remove" in c.args[1]]
    assert len(writes) == 1


@pytest.mark.parametrize("protocol", ["openvpn", "pptp"])
@pytest.mark.parametrize("form", [{}, {"enabled": None}, {"enabled": ""}, {"enabled": "unknown"}])
def test_invalid_vpn_server_status_cannot_enter_state(client, protocol, form):
    resource = VPNServer()
    ctx = Obj(state=ServerConfig(True, protocol))
    responses = [{"enabled": "on"}, {"enabled": "on"}, [], []]
    responses[0 if protocol == "openvpn" else 1] = form
    client.router.request.side_effect = responses * 2
    with pytest.raises(RuntimeError, match="get_vpn_status"):
        asyncio.run(resource.import_state(None, protocol))
    with pytest.raises(RuntimeError, match="get_vpn_status"):
        asyncio.run(resource.read(ctx))


@pytest.mark.parametrize("plain", [True, False], ids=["plain", "encrypted"])
def test_isolation_read_renews_expired_session(client, plain):
    # This read uses ignore_errors=True. Exercise the client's expiry parser.
    router = client.router = TplinkRouterSG("http://mock.invalid", "unused")
    router._logged = True
    router._plain_body = plain
    router.authorize = Mock()
    replies = [
        {"success": False, "errorcode": "timeout"},
        {"success": True, "data": {"enable": True}},
        {"success": True, "data": []},
    ]
    if not plain:
        router._aes_encrypt = Mock(return_value="encrypted")
        router._build_request_signature = Mock(return_value="signature")
        router._aes_decrypt = Mock(side_effect=lambda data: data)
        replies = [{"data": json.dumps(reply)} for reply in replies]
    with patch("tplinkrouterc6u.client.sg.post") as post:
        post.return_value.json.side_effect = replies
        state = asyncio.run(Isolation().import_state(None, "router"))
    assert state.enabled is True
    router.authorize.assert_called_once()


@pytest.mark.parametrize("form", [{}, {"enable": None}, {"enable": ""}, {"enable": "unknown"}])
def test_unreadable_isolation_cannot_enter_state(client, form):
    client.router.request.side_effect = [form, [], form, []]
    resource = Isolation()
    with pytest.raises(RuntimeError, match="Missing device isolation status"):
        asyncio.run(resource.import_state(None, "router"))
    with pytest.raises(RuntimeError, match="Missing device isolation status"):
        asyncio.run(resource.read(Obj(state=Switch(True))))


@pytest.mark.parametrize("desired", [False, True])
def test_unreadable_isolation_write_is_not_confirmed_or_replayed(client, desired):
    client.router.request.side_effect = [{"enable": not desired}, [], {}, {"enable": "unknown"}]
    ctx = Obj(state=Switch(not desired), config=Switch(desired))
    with pytest.raises(RuntimeError, match="set_device_isolation"):
        asyncio.run(Isolation()._update_apply(ctx))
    writes = [c for c in client.router.request.call_args_list if "operation=write" in c.args[1]]
    assert len(writes) == 1


def test_vpn_data_source_counts_pptp_when_openvpn_is_empty(client):
    client.router.request.side_effect = [{"enabled": "off"}, {"enabled": "on"}, {}, {"list": [{}, {}]}]
    state = asyncio.run(VPNServerData().read(None))
    assert (state.openvpn_clients, state.pptp_clients) == (0, 2)
