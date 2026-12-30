"""Exercise the pinned router parsers with offline form responses."""
import asyncio
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl

import pytest
from pyvider.exceptions import ResourceError
from tplinkrouterc6u import SessionExpired, TplinkRouterSG

from tplink_py import TPLinkProvider
from tplink_py.observations import MeshClients, Nodes, VPNServerData
from tplink_py.settings import (
    AccessControl, Block, BlockedDevice, DHCPConfig, DHCPServer, Isolation, ServerConfig, Switch, VPNClient, VPNServer,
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


@pytest.fixture
def dhcp(client):
    row = dict(enable="on", leasetime="120", ipaddr_start="192.168.0.2", ipaddr_end="192.168.0.253",
               gateway="", domain="example.test", pri_dns="9.9.9.9", snd_dns="1.1.1.2")
    client.router.get_ipv4_status = Mock(return_value=Obj(lan_ipv4_dhcp_enable=True))
    return row


@pytest.mark.parametrize("value", ["", "149.112.112.112"])
def test_dhcp_dns_preserves_omitted_fields_and_pool(client, dhcp, value):
    updated = dict(dhcp, snd_dns=value)
    client.router.request.side_effect = [dhcp, dhcp, {}, updated, updated]
    ctx = Obj(state=DHCPConfig(True, "9.9.9.9", "1.1.1.2"), config=DHCPConfig(True, secondary_dns=value))
    actual, _ = asyncio.run(DHCPServer()._update_apply(ctx))
    assert actual == DHCPConfig(True, "9.9.9.9", value)
    path, body = client.router.request.call_args_list[2].args
    assert path == client.router._url_ipv4_dhcps_write
    assert dict(parse_qsl(body, keep_blank_values=True)) == dict(updated, operation="write")


@pytest.mark.parametrize("value", ["::1", "0.0.0.0", "224.0.0.1", "255.255.255.255", "bad"])
def test_invalid_dhcp_dns(value):
    assert asyncio.run(DHCPServer()._validate_config(DHCPConfig(True, value)))


@pytest.mark.parametrize("missing", ["gateway", "leasetime", "pri_dns", "snd_dns"])
def test_incomplete_dhcp_form_refuses_write(client, dhcp, missing):
    del dhcp[missing]
    client.router.request.return_value = dhcp
    ctx = Obj(state=DHCPConfig(True, "9.9.9.9", "1.1.1.2"), config=DHCPConfig(True, "149.112.112.112"))
    with pytest.raises(RuntimeError, match="Incomplete"):
        asyncio.run(DHCPServer()._update_apply(ctx))
    assert all(c.args[1] == "operation=read" for c in client.router.request.call_args_list)


def test_dhcp_dns_checks_pool_after_write(client, dhcp):
    client.router.request.side_effect = [dhcp, {}, dict(dhcp, pri_dns="", leasetime="60")]
    with pytest.raises(RuntimeError, match="Unexpected change"):
        asyncio.run(DHCPServer().write(client.call, DHCPConfig(True, "9.9.9.9", "1.1.1.2"),
                                      DHCPConfig(True, "", "1.1.1.2")))


def test_dhcp_dns_expired_write_is_not_replayed(client, dhcp):
    client.router.request.side_effect = [dhcp, SessionExpired()]
    with pytest.raises(RuntimeError, match="request failed"):
        asyncio.run(DHCPServer().write(client.call, DHCPConfig(True, "9.9.9.9", "1.1.1.2"),
                                      DHCPConfig(True, "", "1.1.1.2")))
    assert client.router.request.call_count == 2


def test_dhcp_dns_drift_between_reads_aborts(client, dhcp):
    client.router.request.side_effect = [dhcp, dict(dhcp, snd_dns="149.112.112.112")]
    ctx = Obj(state=DHCPConfig(True, "9.9.9.9", "1.1.1.2"), config=DHCPConfig(True, ""))
    with pytest.raises(ResourceError, match="replan"):
        asyncio.run(DHCPServer()._update_apply(ctx))
    assert client.router.request.call_count == 2


def test_dhcp_toggle_preserves_unmanaged_dns(client, dhcp):
    updated = dict(dhcp, enable="off")
    client.router.get_ipv4_status.side_effect = [Obj(lan_ipv4_dhcp_enable=True), Obj(lan_ipv4_dhcp_enable=False)]
    client.router.request.side_effect = [dhcp, dhcp, dhcp, {}, updated, updated]
    ctx = Obj(state=DHCPConfig(True, "9.9.9.9", "1.1.1.2"), config=DHCPConfig(False))
    actual, _ = asyncio.run(DHCPServer()._update_apply(ctx))
    assert actual == DHCPConfig(False, "9.9.9.9", "1.1.1.2")
    body = dict(parse_qsl(client.router.request.call_args_list[3].args[1]))
    assert body["pri_dns"] == "9.9.9.9" and body["snd_dns"] == "1.1.1.2"
