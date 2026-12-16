"""Public schema and validation must agree for every declared choice."""
import asyncio
from typing import get_args

import pytest
from tplinkrouterc6u import TplinkRouterSG

from tplink_py.capability import RouterCapability
from tplink_py.dhcp_reservation import DHCPReservation
from tplink_py.port_forward import ForwardProtocol, PortForward, PortForwardConfig
from tplink_py.wireless import (
    Band, ChannelWidth, RadioBand, RadioConfig, TransmitPower, WirelessRadio, WirelessRadioData,
)


@pytest.mark.parametrize("typ, field", [
    (RadioBand, "band"), (ChannelWidth, "channel_width"), (TransmitPower, "transmit_power"),
])
def test_radio_choices_match_both_public_schemas(typ, field):
    values = get_args(typ)
    for component in (WirelessRadio, WirelessRadioData):
        attr = component.get_schema().block.attributes[field]
        assert all(value in attr.description for value in values)
    for value in values:
        config = RadioConfig(**{"band": "5g", field: value})
        assert asyncio.run(WirelessRadio().validate(config)) == []
    bad = RadioConfig(**{"band": "5g", field: "unsupported"})
    errors = asyncio.run(WirelessRadio().validate(bad))
    assert errors and all(value in errors[0] for value in values)


@pytest.mark.parametrize("band", get_args(RadioBand))
def test_data_source_band(band):
    assert asyncio.run(WirelessRadioData().validate(Band(band))) == []
    assert asyncio.run(WirelessRadioData().validate(Band("guest")))


@pytest.mark.parametrize("protocol", get_args(ForwardProtocol))
def test_protocols_match_router_library_and_allow_mixed_case(protocol):
    config = PortForwardConfig("web", "192.0.2.1", "443", "8443", protocol.title())
    assert asyncio.run(PortForward().validate(config)) == []
    payload = TplinkRouterSG._normalize_port_forward(
        config.name, config.external_port, config.internal_port, config.ip, config.protocol)
    assert payload["protocol"] == protocol
    assert protocol in PortForward.get_schema().block.attributes["protocol"].description
    config.protocol = "invalid"
    assert asyncio.run(PortForward().validate(config))


def test_provider_defaults_and_password_sensitivity():
    attrs = RouterCapability.get_schema_contribution()
    assert attrs["password"].sensitive and attrs["password"].required
    assert attrs["username"].default == "admin"
    assert attrs["timeout_seconds"].default == 30
    assert attrs["tls_skip_verify"].default is False
    assert all(attr.description for attr in attrs.values())


def test_computed_and_optional_fields_keep_their_lifecycle():
    for component in (DHCPReservation, PortForward):
        attrs = component.get_schema().block.attributes
        assert attrs["id"].computed and not attrs["id"].optional
        assert attrs["enabled"].optional and attrs["enabled"].computed
        assert attrs["enabled"].default is True
    radio = WirelessRadio.get_schema().block.attributes
    data = WirelessRadioData.get_schema().block.attributes
    assert radio["band"].requires_replace and data["band"].required
    for name in radio.keys() - {"band"}:
        assert radio[name].optional and radio[name].computed and radio[name].default is None
        assert data[name].computed and not data[name].optional
