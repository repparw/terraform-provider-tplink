"""Exercise real session serialization and radio lifecycle against an in-memory AX23."""
import asyncio
import traceback
from types import SimpleNamespace
from urllib.parse import parse_qsl

import pytest
from attrs import asdict
from pyvider.exceptions import ResourceError
from tplinkrouterc6u.common.exception import SessionExpired

from tplink_py import TPLinkProvider
from tplink_py.wireless import Band, RadioConfig, WirelessRadio, WirelessRadioData


class Router:
    def __init__(self):
        self.raw = dict(channel="auto", current_channel="161", htmode="80",
                        hwmode="anacax_5", txpower="high", mu_mimo="on",
                        airtime_fairness="off", enable="on", ssid="private",
                        psk_key="secret", macaddr="readonly", extra="preserve")
        self.other = dict(self.raw, htmode="20", current_channel="6")
        self.writes = []
        self.side_effect = {}

    def authorize(self):
        pass

    def request(self, path, body):
        if path == "admin/wireless?form=wireless_2g":
            assert body == "operation=read"
            return self.other.copy()
        assert path == "admin/wireless?form=wireless_5g"
        if body == "operation=read":
            return self.raw.copy()
        args = dict(parse_qsl(body))
        assert args.pop("operation") == "write"
        self.writes.append(args)
        if isinstance(self.side_effect, Exception):
            raise self.side_effect
        self.raw.update(args)
        if self.side_effect == "cross-band":
            self.other["ssid"] = "unexpected"
        else:
            self.raw.update(self.side_effect)


@pytest.fixture
def router(monkeypatch):
    client = TPLinkProvider()
    client.router = Router()
    monkeypatch.setattr("tplink_py.wireless.provider", lambda: client)
    return client.router


def context(**kwargs):
    state = asyncio.run(WirelessRadio().import_state(None, "5g"))
    return SimpleNamespace(config=RadioConfig("5g", **kwargs), state=state)


def test_import_read_and_data_source_exclude_secrets(router):
    ctx = context()
    radio = WirelessRadio()
    assert asyncio.run(radio.read(ctx)) == ctx.state
    data = asyncio.run(WirelessRadioData().read(SimpleNamespace(config=Band("5g"))))
    assert asdict(data) == {**asdict(ctx.state), "current_channel": "161"}
    assert asdict(ctx.state) == dict(
        band="5g", channel="auto", channel_width="80", transmit_power="high",
        mu_mimo=True, airtime_fairness=False)
    assert router.writes == []


@pytest.mark.parametrize("options, payload", [
    ({"mu_mimo": False}, {"mu_mimo": "off"}),
    ({"channel_width": "40"}, {"channel": "auto", "htmode": "40"}),
    ({"channel": "36"}, {"channel": "36", "htmode": "80"}),
    ({"transmit_power": "middle", "airtime_fairness": True},
     {"txpower": "middle", "airtime_fairness": "on"}),
])
def test_write_preserves_unmanaged_fields(router, options, payload):
    ctx = context(**options)
    router.raw["psk_key"] = "rotated"
    router.side_effect = {"current_channel": "36"}
    state, _ = asyncio.run(WirelessRadio()._update_apply(ctx))
    assert router.writes == [payload]
    assert router.raw["psk_key"] == "rotated"
    assert options.items() <= asdict(state).items()


def test_noop_create_delete_and_band_change_do_not_write(router):
    radio = WirelessRadio()
    ctx = context(mu_mimo=True)
    asyncio.run(radio._update_apply(ctx))
    with pytest.raises(RuntimeError, match="import"):
        asyncio.run(radio._create_apply(ctx))
    asyncio.run(radio._delete_apply(ctx))
    ctx.config.band = "2g"
    with pytest.raises(ValueError):
        asyncio.run(radio._update_apply(ctx))
    assert router.writes == []


def test_stale_plan_and_incomplete_read_fail_before_write(router):
    ctx = context(channel="36")
    router.raw["htmode"] = "40"
    with pytest.raises(ResourceError, match="replan"):
        asyncio.run(WirelessRadio()._update_apply(ctx))
    del router.raw["htmode"]
    with pytest.raises(RuntimeError, match="htmode"):
        asyncio.run(WirelessRadio()._update_apply(ctx))
    assert router.writes == []


@pytest.mark.parametrize("effect", [
    {"mu_mimo": "on"}, {"ssid": "unexpected"}, {"psk_key": "changed"},
    {"extra": "changed"}, {"enable": "off"}, TimeoutError("secret"),
    SessionExpired("expired secret"), "cross-band",
])
def test_failed_or_collateral_write_is_redacted_and_never_replayed(router, effect):
    ctx = context(mu_mimo=False)
    router.side_effect = effect
    with pytest.raises(RuntimeError) as exc:
        asyncio.run(WirelessRadio()._update_apply(ctx))
    assert "secret" not in "".join(traceback.format_exception(exc.value))
    assert router.writes == [{"mu_mimo": "off"}]


@pytest.mark.parametrize("cfg", [
    RadioConfig("guest"), RadioConfig("2g", channel="36"),
    RadioConfig("2g", channel_width="80"), RadioConfig("5g", transmit_power="max"),
    RadioConfig("5g", channel="36&enable=off"),
])
def test_invalid_configuration(cfg):
    assert asyncio.run(WirelessRadio().validate(cfg))
