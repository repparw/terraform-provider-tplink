"""Exercise the pinned router parsers with offline form responses."""
import asyncio
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

import pytest
from tplinkrouterc6u import TplinkRouterSG

from tplink_py import TPLinkProvider
from tplink_py.observations import MeshClients, Nodes
from tplink_py.settings import AccessControl, Block, BlockedDevice, DHCPServer, VPNClient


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


def test_mesh_timeout_does_not_disable_later_discovery(client):
    node = {"mac": "02-00-00-00-00-01", "name": "router", "role": "main_router"}
    client.router.request.side_effect = [TimeoutError(), [node], [node], {"mesh_nclient_list": []}]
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
