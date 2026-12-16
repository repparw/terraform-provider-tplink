"""Read-only firmware data source implemented with the upstream Python library."""
from attrs import define
from pyvider.data_sources import BaseDataSource, register_data_source
from pyvider.resources.context import ResourceContext
from pyvider.schema import PvsSchema, s_data_source

from tplink_py.common import provider
from tplink_py.schema import attributes, option


@define
class FirmwareConfig:
    pass


@define
class FirmwareState:
    model: str = option("Router model name.")
    hardware_version: str = option("Hardware revision.")
    firmware_version: str = option("Firmware version string.")


@register_data_source("tplink_firmware")
class Firmware(BaseDataSource):
    config_class = FirmwareConfig
    state_class = FirmwareState

    @classmethod
    def get_schema(cls) -> PvsSchema:
        return s_data_source(attributes(cls.state_class, cls.config_class))

    async def _validate_config(self, config: FirmwareConfig) -> list[str]:
        return []

    async def read(self, ctx: ResourceContext) -> FirmwareState:
        info = await provider().call("get_firmware")
        return FirmwareState(
            model=info.model,
            hardware_version=info.hardware_version,
            firmware_version=info.firmware_version,
        )
