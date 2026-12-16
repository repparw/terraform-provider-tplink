"""Read-only router status and client inventory."""
from typing import Literal

from attrs import define
from pyvider.data_sources import BaseDataSource, register_data_source
from pyvider.resources.context import ResourceContext
from pyvider.schema import PvsSchema, s_data_source

from tplink_py.common import provider
from tplink_py.dhcp_reservation import DHCPConfig
from tplink_py.port_forward import PortForwardConfig
from tplink_py.schema import attributes, option


@define
class NoInputs:
    pass


@define
class RouterState:
    conn_type: str = option("WAN connection type reported by the router.")
    wan_ip: str = option("WAN IPv4 address.")
    wan_gateway: str = option("WAN gateway address.")
    wan_mac: str = option("WAN interface MAC address.")
    wan_uptime: int = option("WAN connection uptime in seconds.")
    lan_ip: str = option("LAN IPv4 address.")
    lan_mac: str = option("LAN interface MAC address.")
    lan_dhcp_enabled: bool | None = option("Whether the LAN DHCP server is enabled.")
    wan_netmask: str | None = option("WAN IPv4 subnet mask.")
    lan_netmask: str | None = option("LAN IPv4 subnet mask.")
    primary_dns: str | None = option("Primary IPv4 DNS server.")
    secondary_dns: str | None = option("Secondary IPv4 DNS server.")
    cpu_usage: float = option("CPU usage as a fraction of total capacity.")
    mem_usage: float = option("Memory usage as a fraction of total capacity.")
    devices_total: int = option("Total connected devices.")
    wired_total: int = option("Wired clients.")
    wireless_total: int = option("Wireless clients on host networks.")
    guest_wireless_total: int = option("Wireless clients on guest networks.")
    iot_wireless_total: int = option("Wireless clients on IoT networks.")


@register_data_source("tplink_router")
class Router(BaseDataSource):
    config_class = NoInputs
    state_class = RouterState

    @classmethod
    def get_schema(cls) -> PvsSchema:
        return s_data_source(attributes(cls.state_class, cls.config_class))

    async def _validate_config(self, config: NoInputs) -> list[str]:
        return []

    async def read(self, ctx: ResourceContext) -> RouterState:
        s = await provider().call("get_status")
        v4 = await provider().call("get_ipv4_status")
        return RouterState(
            conn_type=s.conn_type or "",
            wan_ip=s.wan_ipv4_addr or "",
            wan_gateway=s.wan_ipv4_gateway or "",
            wan_mac=s.wan_macaddr or "",
            wan_uptime=int(s.wan_ipv4_uptime or 0),
            lan_ip=s.lan_ipv4_addr or "",
            lan_mac=s.lan_macaddr or "",
            lan_dhcp_enabled=v4.lan_ipv4_dhcp_enable,
            wan_netmask=v4.wan_ipv4_netmask, lan_netmask=v4.lan_ipv4_netmask,
            primary_dns=v4.wan_ipv4_pridns, secondary_dns=v4.wan_ipv4_snddns,
            cpu_usage=float(s.cpu_usage or 0),
            mem_usage=float(s.mem_usage or 0),
            devices_total=int(s.clients_total or 0),
            wired_total=int(s.wired_total or 0),
            wireless_total=int(s.wifi_clients_total or 0),
            guest_wireless_total=int(s.guest_clients_total or 0),
            iot_wireless_total=int(s.iot_clients_total or 0),
        )


Segment = Literal["wired", "wifi", "guest", "iot", "unknown"]


@define
class Device:
    hostname: str = option("Device hostname reported by the router.")
    ip: str = option("Assigned IPv4 address.")
    mac: str = option("Device MAC address.")
    ap_name: str | None = option("Serving access point name when available.")
    band: str | None = option("Wireless band when available.")
    type: Segment = option("Connection segment.")


@define
class DevicesState:
    devices: list[Device] = option("Connected devices.")


@register_data_source("tplink_devices")
class Devices(BaseDataSource):
    config_class = NoInputs
    state_class = DevicesState

    @classmethod
    def get_schema(cls) -> PvsSchema:
        return s_data_source(attributes(cls.state_class, cls.config_class))

    async def _validate_config(self, config: NoInputs) -> list[str]:
        return []

    async def read(self, ctx: ResourceContext) -> DevicesState:
        s = await provider().call("get_status")

        def segment(dev) -> Segment:
            typ = dev.type
            if typ.is_iot(): return "iot"
            if typ.is_guest_wifi(): return "guest"
            if typ.is_host_wifi(): return "wifi"
            if typ.value == "wired": return "wired"
            return "unknown"

        return DevicesState(devices=[
            Device(d.hostname or "", d.ipaddr, d.macaddr, d.ap_name, d.type.get_band(), segment(d))
            for d in s.devices
        ])


@define
class ReservationsState:
    max_rules: int | None = option("Reservation capacity when reported by firmware.")
    reservations: list[DHCPConfig] = option("Configured DHCP reservations.")


@register_data_source("tplink_dhcp_reservations")
class Reservations(BaseDataSource):
    config_class = NoInputs
    state_class = ReservationsState

    @classmethod
    def get_schema(cls) -> PvsSchema:
        return s_data_source(attributes(cls.state_class, cls.config_class))

    async def _validate_config(self, config: NoInputs) -> list[str]:
        return []

    async def read(self, ctx: ResourceContext) -> ReservationsState:
        info = await provider().call("get_ipv4_reservations_info")
        return ReservationsState(max_rules=info.max_rules, reservations=[
            DHCPConfig(r.macaddr, r.ipaddr, r.hostname or "", r.enabled) for r in info.reservations
        ])


@define
class ForwardsState:
    rules: list[PortForwardConfig] = option("Configured port-forwarding rules.")


@register_data_source("tplink_port_forwards")
class Forwards(BaseDataSource):
    config_class = NoInputs
    state_class = ForwardsState

    @classmethod
    def get_schema(cls) -> PvsSchema:
        return s_data_source(attributes(cls.state_class, cls.config_class))

    async def _validate_config(self, config: NoInputs) -> list[str]:
        return []

    async def read(self, ctx: ResourceContext) -> ForwardsState:
        rules = await provider().call("get_ipv4_port_forwards")
        return ForwardsState(rules=[
            PortForwardConfig(r.name, r.ipaddr, r.external_port, r.internal_port,
                              r.protocol, r.enabled) for r in rules
        ])
