"""Import-only AX23 radios. Raw wireless forms contain credentials."""
from typing import Literal, get_args
from urllib.parse import urlencode

from attrs import asdict, define, fields
from pyvider.data_sources import BaseDataSource, register_data_source
from pyvider.resources import BaseResource, register_resource
from pyvider.schema import s_data_source, s_resource

from tplink_py.common import RouterLoginError, provider
from tplink_py.schema import attributes, choice_errors, option, value_type

RadioBand = Literal["2g", "5g"]
ChannelWidth = Literal["auto", "20", "40", "80"]
TransmitPower = Literal["low", "middle", "high"]
FORMS = {band: f"admin/wireless?form=wireless_{band}" for band in get_args(RadioBand)}


@define
class Band:
    band: RadioBand = option("Radio band and import ID.", replace=True)


@define
class RadioConfig(Band):
    channel: str | None = option("Channel number or auto for automatic selection.",
                                 default=None, wire="channel")
    channel_width: ChannelWidth | None = option(
        "Width in MHz. Only 5 GHz supports 80 MHz.", default=None, wire="htmode")
    transmit_power: TransmitPower | None = option(
        "Transmit power level.", default=None, wire="txpower")
    mu_mimo: bool | None = option(
        "Allow simultaneous transmissions to multiple clients.", default=None, wire="mu_mimo")
    airtime_fairness: bool | None = option(
        "Balance airtime across clients.", default=None, wire="airtime_fairness")


RADIO_FIELDS = tuple(f for f in fields(RadioConfig) if f.metadata["wire"])


def validate(cfg):
    errors = choice_errors(cfg)
    if cfg.channel not in (None, "auto"):
        channels = range(1, 15) if cfg.band == "2g" else (
            *range(36, 65, 4), *range(100, 145, 4), *range(149, 166, 4))
        if cfg.channel not in {str(n) for n in channels}:
            errors.append("Invalid channel for radio band")
    if cfg.band == "2g" and cfg.channel_width == "80":
        errors.append("Only 5 GHz supports 80 MHz")
    return errors


def project(band, raw):
    values = {}
    for attr in RADIO_FIELDS:
        key = attr.metadata["wire"]
        value = raw.get(key)
        if not isinstance(value, str) or not value:
            raise RuntimeError(f"Missing or unsupported radio field: {key}")
        if value_type(attr) is bool:
            if value not in ("on", "off"):
                raise RuntimeError(f"Invalid radio flag: {key}")
            value = value == "on"
        values[attr.name] = value
    state = RadioConfig(band, **values)
    if validate(state):
        raise RuntimeError("Unsupported radio settings returned by router")
    return state


async def request(call, band, update=None):
    if band not in FORMS:
        raise ValueError(f"Radio band must be one of {', '.join(FORMS)}")
    body = urlencode({"operation": "write", **update}) if update else "operation=read"
    try:
        if update:
            await call("request", FORMS[band], body, retry_session=False)
            return
        result = await call("request", FORMS[band], body)
    except RouterLoginError:
        raise
    except Exception:
        # The SG client can include decrypted responses in its errors.
        raise RuntimeError("Wireless request failed. Refresh before retrying.") from None
    if not isinstance(result, dict):
        raise RuntimeError("Invalid wireless radio response")
    return result


def verify_settings(expected, actual):
    # Automatic selection can move the operating channel at any time.
    if {k: v for k, v in expected.items() if k != "current_channel"} != {
        k: v for k, v in actual.items() if k != "current_channel"
    }:
        raise RuntimeError("Unexpected radio settings after write. Refresh and inspect the router.")


async def read_radio(band):
    return project(band, await request(provider().call, band))


@define
class RadioStatus(RadioConfig):
    current_channel: str | None = option("Operating channel selected by the radio.", kw_only=True)


@register_data_source("tplink_wireless_radio")
class WirelessRadioData(BaseDataSource):
    config_class = Band
    state_class = RadioStatus

    @classmethod
    def get_schema(cls):
        return s_data_source(attributes(cls.state_class, cls.config_class))

    async def _validate_config(self, config):
        return choice_errors(config)

    async def read(self, ctx):
        band = ctx.config.band
        raw = await request(provider().call, band)
        channel = raw.get("current_channel")
        return RadioStatus(**asdict(project(band, raw)),
                           current_channel=str(channel) if channel is not None else None)


@register_resource("tplink_wireless_radio")
class WirelessRadio(BaseResource):
    config_class = RadioConfig
    state_class = RadioConfig

    @classmethod
    def get_schema(cls):
        return s_resource(attributes(cls.state_class, cls.config_class, resource=True))

    async def _validate_config(self, config):
        return validate(config)

    async def import_state(self, ctx, import_id):
        return await read_radio(import_id)

    async def read(self, ctx):
        return await read_radio(ctx.state.band) if ctx.state else None

    async def _create_apply(self, ctx):
        raise RuntimeError("Existing wireless radios must be imported by band")

    async def _delete_apply(self, ctx):
        # Forget management only. A physical radio must never be disabled.
        pass

    async def _update_apply(self, ctx):
        cfg = ctx.config
        if not ctx.state or cfg.band != ctx.state.band or validate(cfg):
            raise ValueError("Invalid radio update. Import the intended band.")
        client = provider()
        async with client.lock:
            call = client.call_locked
            before = await request(call, cfg.band)
            current = project(cfg.band, before)
            changes = {}
            for attr in RADIO_FIELDS:
                name, key = attr.name, attr.metadata["wire"]
                wanted = getattr(cfg, name)
                if wanted is None or wanted == getattr(current, name):
                    continue
                if value_type(attr) is bool:
                    wanted = "on" if wanted else "off"
                changes[key] = wanted
            if not changes:
                return current, None
            if current != ctx.state:
                raise RuntimeError("Radio changed since planning. Refresh and replan.")
            # Channel and width are coupled. Preserve the live companion value.
            if changes.keys() & {"channel", "htmode"}:
                for key in ("channel", "htmode"):
                    changes.setdefault(key, before[key])
            other_band = "2g" if cfg.band == "5g" else "5g"
            other = await request(call, other_band)
            project(other_band, other)
            await request(call, cfg.band, changes)
            after = await request(call, cfg.band)
            verify_settings({**before, **changes}, after)
            verify_settings(other, await request(call, other_band))
            return project(cfg.band, after), None
