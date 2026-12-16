"""Exercise the failure paths a successful plan and apply cannot cover."""
import asyncio
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

import pytest
from attrs import asdict

from tplink_py.observations import VPNClientData
from tplink_py.settings import (
    SETTINGS, AccessConfig, AccessControl, BlockedDevice, ClientConfig, Network, NetworkConfig,
    VPNClient, network_state,
)


def update(resource, old, new, call):
    client = Obj(lock=asyncio.Lock(), call_locked=call)
    with patch("tplink_py.settings.provider", return_value=client):
        return asyncio.run(resource._update_apply(Obj(state=old, config=new)))


@pytest.mark.parametrize("resource", [cls for cls in SETTINGS if cls is not BlockedDevice])
def test_unimported_settings_never_create_or_delete_hardware(resource):
    with patch("tplink_py.settings.provider") as client:
        with pytest.raises(RuntimeError, match="Import"):
            asyncio.run(resource()._create_apply(None))
        asyncio.run(resource()._delete_apply(None))
        client.assert_not_called()


def test_policy_drift_aborts_before_write():
    call = AsyncMock(return_value=Obj(enable=False, mode="whitelist"))
    with pytest.raises(RuntimeError, match="replan"):
        update(AccessControl(), AccessConfig(False, "blacklist"), AccessConfig(True), call)
    assert call.await_count == 1


def test_policy_selected_before_enabling_and_no_replay():
    call = AsyncMock(side_effect=[Obj(enable=False, mode="whitelist"), None, None,
                                 Obj(enable=True, mode="blacklist")])
    update(AccessControl(), AccessConfig(False, "whitelist"), AccessConfig(True, "blacklist"), call)
    assert [c.kwargs for c in call.await_args_list[1:3]] == [
        {"mode": "blacklist", "retry_session": False}, {"enable": True, "retry_session": False}]


def test_ignored_write_is_detected():
    call = AsyncMock(return_value=Obj(enable=False, mode="blacklist"))
    with pytest.raises(RuntimeError, match="did not retain"):
        update(AccessControl(), AccessConfig(False, "blacklist"), AccessConfig(True), call)


def test_ambiguous_vpn_profile_prevents_even_disabling_client():
    call = AsyncMock(return_value=Obj(enabled=True, servers=[Obj(id="one", active=False)] * 2))
    with pytest.raises(ValueError, match="exactly one"):
        update(VPNClient(), ClientConfig(True, ""), ClientConfig(False, "one"), call)
    assert all(c.args[0] == "get_vpn_client_status" for c in call.await_args_list)


def test_vpn_error_does_not_expose_decrypted_response():
    client = Obj(call=AsyncMock(side_effect=ValueError("decrypted password")))
    with patch("tplink_py.observations.provider", return_value=client):
        with pytest.raises(RuntimeError) as error:
            asyncio.run(VPNClientData().read(None))
    assert "password" not in str(error.value)
    assert error.value.__suppress_context__


def test_no_implicit_open_network_or_secret_in_state():
    raw = dict(enable="off", hidden="off", ssid="guest", encryption="none", portal_password="secret")
    old = network_state("guest_2g", raw)
    assert "secret" not in str(asdict(old))
    call = AsyncMock(return_value=raw)
    with pytest.raises(ValueError, match="only be disabled"):
        update(Network(), old, NetworkConfig("guest_2g", enabled=True), call)
    assert all(c.args[-1] == "operation=read" for c in call.await_args_list)


def test_cross_band_side_effect_is_detected_without_exposing_key():
    raw = dict(enable="on", hidden="off", ssid="office", encryption="psk",
               psk_version="rsn", psk_cipher="aes", psk_key="secret")
    call = AsyncMock(side_effect=[raw, raw, raw, None, dict(raw, hidden="on"), dict(raw, ssid="other")])
    with pytest.raises(RuntimeError, match="Unexpected radio") as error:
        update(Network(), network_state("host_2g", raw), NetworkConfig("host_2g", hidden=True), call)
    assert "secret" not in str(error.value)
    write = call.await_args_list[3]
    assert write.args[-1] == "operation=write&hidden=on"
    assert write.kwargs == {"retry_session": False}


@pytest.mark.parametrize("ssid", ["", "é" * 17, "bad\nname"])
def test_ssid_byte_length_and_control_characters(ssid):
    assert asyncio.run(Network().validate(NetworkConfig("host_5g", ssid=ssid)))
