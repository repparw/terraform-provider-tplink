"""Opt-in snapshots. Only explicitly selected fields reach Terraform state."""
from attrs import define
from pyvider.data_sources import BaseDataSource, register_data_source
from pyvider.schema import s_data_source

from tplink_py.common import provider, safe_call
from tplink_py.data_sources import NoInputs
from tplink_py.schema import attributes, choice_errors, option
from tplink_py.settings import AccessMode, Network, NetworkConfig, NetworkKey


class Snapshot(BaseDataSource):
    config_class = NoInputs

    @classmethod
    def get_schema(cls):
        return s_data_source(attributes(cls.state_class, cls.config_class))

    async def _validate_config(self, config):
        return []


@define
class Lease:
    mac: str = option("Client MAC address.")
    ip: str = option("Leased IPv4 address.")
    hostname: str = option("Client hostname.")
    remaining: str = option("Remaining lease time in the router's display format.")


@define
class LeasesState:
    leases: list[Lease] = option("Current DHCP leases, including dynamic assignments.")


@register_data_source("tplink_dhcp_leases")
class Leases(Snapshot):
    state_class = LeasesState

    async def read(self, ctx):
        rows = await safe_call(provider().call, "get_ipv4_dhcp_leases")
        return LeasesState([Lease(r.macaddr, r.ipaddr, r.hostname or "", str(r.lease_time)) for r in rows])


@define
class IPv6State:
    enabled: bool | None = option("Whether WAN IPv6 is enabled.")
    status: str | None = option("WAN IPv6 connection state.")
    connection_type: str | None = option("WAN IPv6 connection type.")
    address: str | None = option("WAN IPv6 address.")
    gateway: str | None = option("WAN IPv6 gateway.")
    primary_dns: str | None = option("Primary IPv6 DNS server.")
    secondary_dns: str | None = option("Secondary IPv6 DNS server.")
    site_prefix: str | None = option("Delegated site prefix address without prefix length.")


@register_data_source("tplink_ipv6")
class IPv6(Snapshot):
    state_class = IPv6State

    async def read(self, ctx):
        s = await safe_call(provider().call, "get_ipv6_status")
        return IPv6State(s.wan_ipv6_enabled, s.wan_ipv6_conn_status, s.wan_ipv6_conntype,
                         s.wan_ipv6_addr, s.wan_ipv6_gateway,
                         str(s.wan_ipv6_pridns) if s.wan_ipv6_pridns else None,
                         str(s.wan_ipv6_snddns) if s.wan_ipv6_snddns else None, s.ipv6_site_prefix)


@define
class Port:
    port: int = option("Physical port number. Zero identifies the WAN port.")
    link_up: bool | None = option("Whether a physical link is present.")
    speed_mbps: int | None = option("Negotiated Ethernet speed in Mbps.")
    duplex: str | None = option("Negotiated duplex mode.")


@define
class PortsState:
    ports: list[Port] = option("WAN and LAN links.")


@register_data_source("tplink_ethernet_ports")
class Ports(Snapshot):
    state_class = PortsState

    async def read(self, ctx):
        rows = await safe_call(provider().call, "get_port_status")
        return PortsState([Port(p.port, p.link_up, p.negotiated_speed, p.negotiated_duplex) for p in rows])


@define
class Node:
    mac: str | None = option("Mesh node MAC address.")
    parent_mac: str | None = option("Parent node MAC if reported.")
    ip: str | None = option("Node IPv4 address.")
    name: str | None = option("Node display name.")
    model: str | None = option("Hardware model.")
    role: str | None = option("Main router or satellite role.")
    status: str | None = option("Node connection state.")
    client_count: int | None = option("Number of attached clients.")


@define
class NodesState:
    nodes: list[Node] = option("Mesh topology reported by the main router.")


@register_data_source("tplink_mesh_nodes")
class Nodes(Snapshot):
    state_class = NodesState

    async def read(self, ctx):
        nodes = await safe_call(provider().call, "get_mesh_nodes")
        return NodesState([Node(n.macaddr, n.parent_macaddr, n.ipaddr, n.name, n.model,
                                n.role, n.status, n.client_num) for n in nodes])


@define
class Association:
    ap_mac: str | None = option("Access point MAC address.")
    mac: str | None = option("Client MAC address.")
    connection: str | None = option("Connection type reported by the access point.")
    signal: int | None = option("Client signal in router units.")
    rx_rate: int | None = option("Receive rate in router units.")
    tx_rate: int | None = option("Transmit rate in router units.")


@define
class Backhaul:
    ap_mac: str | None = option("Access point MAC address.")
    name: str | None = option("Access point name.")
    speed_2g: int | None = option("2.4 GHz backhaul speed in router units.")
    speed_5g: int | None = option("5 GHz backhaul speed in router units.")
    signal_2g: int | None = option("2.4 GHz backhaul signal in router units.")
    signal_5g: int | None = option("5 GHz backhaul signal in router units.")


@define
class MeshState:
    access_points: list[Backhaul] = option("Access points and their upstream links.")
    clients: list[Association] = option("Client associations grouped by access point MAC.")


@register_data_source("tplink_mesh_clients")
class MeshClients(Snapshot):
    state_class = MeshState

    async def read(self, ctx):
        aps = await safe_call(provider().call, "get_mesh_clients")
        return MeshState(
            [Backhaul(a.macaddr, a.name, a.link_speed_24g, a.link_speed_5g,
                      a.signal_strength_24g, a.signal_strength_5g) for a in aps],
            [Association(a.macaddr, c.macaddr, c.connection_type, c.signal, c.rx_rate, c.tx_rate)
             for a in aps for c in a.clients],
        )


@define
class Stats:
    mac: str = option("Client MAC address.")
    online_time: float | None = option("Client uptime in seconds.")
    up_speed: int | None = option("Upload speed in router units.")
    down_speed: int | None = option("Download speed in router units.")
    traffic_usage: int | None = option("Traffic counter in router units.")
    signal: int | None = option("Client signal in router units.")


@define
class StatsState:
    devices: list[Stats] = option("Per-client traffic and signal snapshot.")


@register_data_source("tplink_device_stats")
class DeviceStats(Snapshot):
    state_class = StatsState

    async def read(self, ctx):
        s = await safe_call(provider().call, "get_status")
        return StatsState([Stats(d.macaddr, d.online_time, d.up_speed, d.down_speed,
                                 d.traffic_usage, d.signal) for d in s.devices])


@define
class VPNState:
    openvpn_enabled: bool | None = option("OpenVPN server enabled.")
    pptp_enabled: bool | None = option("PPTP server enabled.")
    openvpn_clients: int = option("Connected OpenVPN clients.")
    pptp_clients: int = option("Connected PPTP clients.")


@register_data_source("tplink_vpn_server")
class VPNServerData(Snapshot):
    state_class = VPNState

    async def read(self, ctx):
        s = await safe_call(provider().call, "get_vpn_status")
        return VPNState(s.openvpn_enable, s.pptpvpn_enable, s.openvpn_clients_total, s.pptpvpn_clients_total)


@define
class Server:
    id: str = option("Existing VPN profile identifier.")
    name: str = option("Profile display name.")
    protocol: str = option("Tunnel protocol.")
    active: bool = option("Whether this profile is selected.")
    status: str | None = option("Connection status.")


@define
class Client:
    mac: str = option("Device MAC address.")
    name: str = option("Device display name.")
    enabled: bool = option("Route this device through the VPN.")


@define
class VPNClientState:
    enabled: bool = option("VPN client enabled.")
    servers: list[Server] = option("Configured VPN profiles without credentials.")
    devices: list[Client] = option("Configured VPN device assignments.")


@register_data_source("tplink_vpn_client")
class VPNClientData(Snapshot):
    state_class = VPNClientState

    async def read(self, ctx):
        s = await safe_call(provider().call, "get_vpn_client_status")
        return VPNClientState(s.enabled, [Server(str(p.id), p.name, p.protocol.value, p.active, p.status)
                                          for p in s.servers],
                              [Client(d.macaddr, d.name, d.enabled) for d in s.devices])


@define
class ListedDevice:
    mac: str = option("Device MAC address.")
    hostname: str = option("Device display name.")


@define
class AccessState:
    enabled: bool = option("Whether access control is enabled.")
    mode: AccessMode = option("Active access control policy.")
    blocked_devices: list[ListedDevice] = option("Blacklist entries, including inactive entries.")


@register_data_source("tplink_access_control")
class AccessData(Snapshot):
    state_class = AccessState

    async def read(self, ctx):
        s = await safe_call(provider().call, "get_access_control")
        rows = await safe_call(provider().call, "get_blocked_devices")
        return AccessState(s.enable, s.mode, [ListedDevice(d.macaddr, d.hostname) for d in rows])


@define
class IsolationState:
    enabled: bool | None = option("Whether device isolation is enabled.")
    devices: list[ListedDevice] = option("Devices on the isolation list.")


@register_data_source("tplink_device_isolation")
class IsolationData(Snapshot):
    state_class = IsolationState

    async def read(self, ctx):
        s = await safe_call(provider().call, "get_device_isolation")
        return IsolationState(s.enable, [ListedDevice(d.macaddr, d.hostname) for d in s.devices])


SNAPSHOTS = (Leases, IPv6, Ports, Nodes, MeshClients, DeviceStats, VPNServerData,
             VPNClientData, AccessData, IsolationData)


@register_data_source("tplink_wireless_network")
class NetworkData(Snapshot):
    config_class = NetworkKey
    state_class = NetworkConfig

    async def _validate_config(self, config):
        return choice_errors(config)

    async def read(self, ctx):
        return await Network().fetch(provider().call, ctx.config.network)
