"""Existing router settings. Import adopts a setting and destroy forgets it."""
from ipaddress import IPv4Address
from types import SimpleNamespace
from typing import Literal, get_args
from urllib.parse import urlencode

from attrs import define, evolve, fields
from pyvider.resources import BaseResource, register_resource
from pyvider.schema import s_resource
from tplinkrouterc6u.common.package_enum import Connection, VPN
from tplinkrouterc6u import TplinkRouterSG

from tplink_py.common import provider, safe_call, unchanged_row
from tplink_py.dhcp_reservation import normalized_mac
from tplink_py.schema import attributes, choice_errors, option
from tplink_py.wireless import verify_settings


@define
class Switch:
    enabled: bool = option("Whether this service is enabled.")


class Setting(BaseResource):
    config_class = state_class = Switch
    identity = None

    @classmethod
    def get_schema(cls):
        return s_resource(attributes(cls.state_class, cls.config_class, resource=True))

    async def _validate_config(self, config):
        return choice_errors(config)

    def key(self, state):
        return getattr(state, self.identity) if self.identity else "router"

    async def import_state(self, ctx, import_id):
        if not self.identity and import_id != "router":
            raise ValueError("Import this setting using router")
        state = await self.fetch(provider().call, import_id)
        if state is None:
            raise ValueError("No existing setting for this import ID")
        return state

    async def read(self, ctx):
        if ctx.state is None:
            return None
        return await self.fetch(provider().call, self.key(ctx.state))

    async def _create_apply(self, ctx):
        raise RuntimeError("Import the existing router setting before updating it")

    async def _delete_apply(self, ctx):
        pass

    async def _update_apply(self, ctx):
        cfg = ctx.config
        if not ctx.state or self.key(cfg) != self.key(ctx.state) or await self._validate_config(cfg):
            raise ValueError("Invalid setting update. Check the import identity and configuration.")
        client = provider()
        async with client.lock:
            call = client.call_locked
            current = await self.fetch(call, self.key(cfg))
            if current is None:
                raise RuntimeError("Setting disappeared since planning. Refresh and replan.")
            changes = {f.name: getattr(cfg, f.name) for f in fields(type(cfg))
                       if getattr(cfg, f.name) is not None and getattr(cfg, f.name) != getattr(current, f.name)}
            if not changes:
                return current, None
            unchanged_row("Setting", ctx.state, current)
            desired = evolve(current, **changes)
            await self.write(call, current, desired)
            return await self.verify(call, desired), None

    async def verify(self, call, expected):
        actual = await self.fetch(call, self.key(expected))
        if actual != expected:
            raise RuntimeError("Router did not retain the requested settings. Refresh before retrying.")
        return actual


@define
class DHCPConfig(Switch):
    primary_dns: str | None = option("Primary IPv4 DNS server advertised to DHCP clients.", default=None)
    secondary_dns: str | None = option("Secondary IPv4 DNS server advertised to DHCP clients.", default=None)


def dhcp_config(row):
    if row.get("enable") not in ("on", "off") or not all(
        isinstance(row.get(key), str) for key in ("pri_dns", "snd_dns")
    ):
        raise RuntimeError("Incomplete DHCP server settings")
    return DHCPConfig(row["enable"] == "on", row["pri_dns"], row["snd_dns"])


@register_resource("tplink_dhcp_server")
class DHCPServer(Setting):
    config_class = state_class = DHCPConfig

    async def _validate_config(self, config):
        errors = []
        for name in ("primary_dns", "secondary_dns"):
            value = getattr(config, name)
            if value not in (None, ""):
                try:
                    address = IPv4Address(value)
                    if address.is_unspecified or address.is_multicast or address == IPv4Address("255.255.255.255"):
                        raise ValueError
                except ValueError:
                    errors.append(f"{name} must be a unicast IPv4 address or an empty string")
        return errors

    async def fetch(self, call, key):
        s = await safe_call(call, "get_ipv4_status")
        if s.lan_ipv4_dhcp_enable is None:
            raise RuntimeError("Missing DHCP server status")
        row = await safe_call(call, "request", provider().router._url_ipv4_dhcps, "operation=read")
        current = dhcp_config(row)
        if current.enabled != s.lan_ipv4_dhcp_enable:
            raise RuntimeError("Inconsistent DHCP server status")
        return current

    async def write(self, call, old, new):
        router = provider().router
        path = router._url_ipv4_dhcps
        before = await safe_call(call, "request", path, "operation=read")
        unchanged_row("DHCP server", old, dhcp_config(before))
        expected = {**before, "enable": "on" if new.enabled else "off",
                    "pri_dns": new.primary_dns, "snd_dns": new.secondary_dns}
        if (old.primary_dns, old.secondary_dns) == (new.primary_dns, new.secondary_dns):
            await safe_call(call, "set_ipv4_dhcps", new.enabled, retry_session=False)
        else:
            # AX23 sends the complete pool and explicit blanks when clearing DNS.
            keys = ("enable", "ipaddr_start", "ipaddr_end", "leasetime", "gateway", "pri_dns", "snd_dns")
            if not all(isinstance(before.get(k), str) for k in keys) or not all(
                before[k] for k in ("ipaddr_start", "ipaddr_end", "leasetime")
            ):
                raise RuntimeError("Incomplete DHCP pool settings")
            payload = {k: expected[k] for k in keys}
            if before.get("domain"):
                payload["domain"] = before["domain"]
            await safe_call(call, "request", router._url_ipv4_dhcps_write,
                            urlencode({"operation": "write", **payload}), retry_session=False)
        after = await safe_call(call, "request", path, "operation=read")
        if after != expected:
            raise RuntimeError("Unexpected change to DHCP server settings")


@register_resource("tplink_device_isolation")
class Isolation(Setting):
    async def fetch(self, call, key):
        s = await safe_call(call, "get_device_isolation")
        if s.enable is None:
            raise RuntimeError("Missing device isolation status")
        return Switch(s.enable)

    async def write(self, call, old, new):
        await safe_call(call, "set_device_isolation", new.enabled, retry_session=False)


AccessMode = Literal["blacklist", "whitelist"]


@define
class AccessConfig(Switch):
    mode: AccessMode | None = option(
        "Policy to use. Verify allowed devices before enabling a whitelist.", default=None)


@register_resource("tplink_access_control")
class AccessControl(Setting):
    config_class = state_class = AccessConfig

    async def fetch(self, call, key):
        s = await safe_call(call, "get_access_control")
        return AccessConfig(s.enable, s.mode)

    async def write(self, call, old, new):
        # Select the policy before enabling it, or disable before changing policy.
        if old.enabled and not new.enabled:
            await safe_call(call, "set_access_control", enable=False, retry_session=False)
            if old.mode != new.mode:
                await self.verify(call, evolve(old, enabled=False))
        if old.mode != new.mode:
            await safe_call(call, "set_access_control", mode=new.mode, retry_session=False)
        if not old.enabled and new.enabled:
            if old.mode != new.mode:
                await self.verify(call, evolve(new, enabled=False))
            await safe_call(call, "set_access_control", enable=True, retry_session=False)


ServerProtocol = Literal["openvpn", "pptp"]


@define
class ServerConfig(Switch):
    protocol: ServerProtocol = option("Existing VPN server and import ID.", replace=True)


@register_resource("tplink_vpn_server")
class VPNServer(Setting):
    identity = "protocol"
    config_class = state_class = ServerConfig

    async def fetch(self, call, key):
        if key not in get_args(ServerProtocol):
            raise ValueError("Invalid VPN protocol")
        s = await safe_call(call, "get_vpn_status")
        enabled = s.openvpn_enable if key == "openvpn" else s.pptpvpn_enable
        if enabled is None:
            raise RuntimeError("Missing VPN server status")
        return ServerConfig(enabled, key)

    async def write(self, call, old, new):
        protocol = VPN.OPEN_VPN if new.protocol == "openvpn" else VPN.PPTP_VPN
        router = provider().router
        path = router._url_openvpn if protocol == VPN.OPEN_VPN else router._url_pptpd
        before = await safe_call(call, "request", path, "operation=read")
        if before.get("enabled") != ("on" if old.enabled else "off"):
            raise RuntimeError("Inconsistent VPN server status")
        await safe_call(call, "set_vpn", protocol, new.enabled, retry_session=False)
        after = await safe_call(call, "request", path, "operation=read")
        if after != {**before, "enabled": "on" if new.enabled else "off"}:
            raise RuntimeError("Unexpected change to VPN server settings")


@define
class ClientConfig(Switch):
    server_id: str | None = option("Existing profile ID. An empty string deselects the active profile.",
                                   default=None)


@register_resource("tplink_vpn_client")
class VPNClient(Setting):
    config_class = state_class = ClientConfig

    @staticmethod
    def from_status(status):
        active = [p.id for p in status.servers if p.active]
        if len(active) > 1 or (active and not active[0]):
            raise RuntimeError("Ambiguous active VPN profile")
        return ClientConfig(status.enabled, active[0] if active else "")

    async def fetch(self, call, key):
        return self.from_status(await safe_call(call, "get_vpn_client_status"))

    async def write(self, call, old, new):
        if new.server_id != old.server_id:
            s = await safe_call(call, "get_vpn_client_status")
            unchanged_row("VPN client", old, self.from_status(s))
            target = new.server_id or old.server_id
            if sum(p.id == target for p in s.servers) != 1:
                raise ValueError("Expected exactly one matching VPN profile")
        if old.enabled and not new.enabled:
            await safe_call(call, "set_vpn_client", False, retry_session=False)
            if old.server_id != new.server_id:
                await self.verify(call, evolve(old, enabled=False))
        if new.server_id != old.server_id:
            await safe_call(call, "set_vpn_client_server", target, bool(new.server_id), retry_session=False)
        if not old.enabled and new.enabled:
            if old.server_id != new.server_id:
                await self.verify(call, evolve(new, enabled=False))
            await safe_call(call, "set_vpn_client", True, retry_session=False)


@define
class Assignment(Switch):
    mac: str = option("MAC address of an existing VPN device and import ID.")


@register_resource("tplink_vpn_client_device")
class VPNDevice(Setting):
    identity = "mac"
    config_class = state_class = Assignment

    async def _validate_config(self, config):
        return mac_errors(config.mac)

    async def _update(self, ctx, base_plan):
        if (ctx.state is not None and ctx.config is not None
                and normalized_mac(ctx.config.mac) != normalized_mac(ctx.state.mac)):
            ctx.require_replace("mac")
        return base_plan, None

    async def _update_apply(self, ctx):
        if (ctx.state is not None and ctx.config is not None
                and not mac_errors(ctx.config.mac) and not mac_errors(ctx.state.mac)
                and ctx.config.mac != ctx.state.mac
                and normalized_mac(ctx.config.mac) == normalized_mac(ctx.state.mac)):
            aligned = evolve(ctx.state, mac=ctx.config.mac)
            ctx = SimpleNamespace(state=aligned, config=ctx.config)
        return await super()._update_apply(ctx)

    async def fetch(self, call, key):
        mac = normalized_mac(key)
        s = await safe_call(call, "get_vpn_client_status")
        rows = [d for d in s.devices if normalized_mac(d.macaddr) == mac]
        if len(rows) > 1:
            raise RuntimeError("Duplicate VPN devices for this MAC")
        return Assignment(rows[0].enabled, key) if rows else None

    async def write(self, call, old, new):
        await safe_call(call, "set_vpn_client_device", new.mac, new.enabled, retry_session=False)


def mac_errors(mac):
    try:
        normalized_mac(mac)
    except (ValueError, TypeError):
        return ["Invalid device MAC address"]
    return []


@define
class Block:
    mac: str = option("Blacklist entry MAC address and import ID.", replace=True)


@register_resource("tplink_blocked_device")
class BlockedDevice(BaseResource):
    config_class = state_class = Block

    @classmethod
    def get_schema(cls):
        return s_resource(attributes(Block, Block, resource=True))

    async def _validate_config(self, config):
        return mac_errors(config.mac)

    async def lookup(self, call, key):
        mac = normalized_mac(key)
        rows = await safe_call(call, "get_blocked_devices")
        matches = [d for d in rows if normalized_mac(d.macaddr) == mac]
        if len(matches) > 1:
            raise RuntimeError("Duplicate blacklist entry")
        return Block(key) if matches else None

    async def import_state(self, ctx, import_id):
        state = await self.lookup(provider().call, import_id)
        if not state:
            raise ValueError("No matching blacklist entry")
        return state

    async def read(self, ctx):
        return await self.lookup(provider().call, ctx.state.mac) if ctx.state else None

    async def _create_apply(self, ctx):
        client = provider()
        async with client.lock:
            call = client.call_locked
            mac = ctx.config.mac
            if await self.lookup(call, mac):
                raise RuntimeError("Import the existing blacklist entry")
            await safe_call(call, "block_device", mac, retry_session=False)
            if not await self.lookup(call, mac):
                raise RuntimeError("Blacklist entry did not persist")
            return Block(mac), None

    async def _update_apply(self, ctx):
        raise RuntimeError("Replace the blacklist entry to change its MAC")

    async def _delete_apply(self, ctx):
        if not ctx.state:
            return
        client = provider()
        async with client.lock:
            call = client.call_locked
            mac = ctx.state.mac
            if await self.lookup(call, mac):
                try:
                    await call("unblock_device", mac, retry_session=False)
                except Exception:
                    raise RuntimeError(
                        "Blacklist removal could not be verified. Inspect all entries before retrying."
                    ) from None


NetworkID = Literal["host_2g", "host_5g", "guest_2g", "guest_5g", "iot_2g", "iot_5g"]
Security = Literal["open", "wpa2", "wpa2_wpa3"]
SECURITY = {"open": ("none", None), "wpa2": ("psk", "rsn"),
            "wpa2_wpa3": ("psk_sae", "sae_transition")}


@define
class NetworkKey:
    network: NetworkID = option("Network and band to import.", replace=True)


@define
class NetworkConfig(NetworkKey):
    enabled: bool | None = option("Enable this network.", default=None)
    ssid: str | None = option("Network name, up to 32 UTF-8 bytes.", default=None)
    hidden: bool | None = option("Hide the network name.", default=None)
    security: Security | None = option(
        "Existing security mode. Open networks can only be inspected or disabled. "
        "Set the password through the router before changing protected modes.", default=None)


def network_path(key):
    if key not in get_args(NetworkID):
        raise ValueError("Unsupported wireless network")
    return "admin/wireless?form=" + TplinkRouterSG._WIFI_FORM_NAMES[Connection(key)]


def network_state(key, raw):
    for flag in ("enable", "hidden"):
        if raw.get(flag) not in ("on", "off"):
            raise RuntimeError("Missing wireless network flags")
    for mode, (encryption, version) in SECURITY.items():
        if raw.get("encryption") == encryption and (version is None or (
                raw.get("psk_version") == version and raw.get("psk_cipher") == "aes")):
            break
    else:
        raise RuntimeError("Unsupported network security mode")
    return NetworkConfig(key, raw["enable"] == "on", raw["ssid"], raw["hidden"] == "on", mode)


@register_resource("tplink_wireless_network")
class Network(Setting):
    identity = "network"
    config_class = state_class = NetworkConfig

    async def _validate_config(self, config):
        errors = choice_errors(config)
        if config.ssid is not None and (not 1 <= len(config.ssid.encode()) <= 32 or
                                        any(ord(c) < 32 or ord(c) == 127 for c in config.ssid)):
            errors.append("SSID must contain 1 to 32 UTF-8 bytes without control characters")
        if config.enabled and config.security == "open":
            errors.append("Cannot enable an open wireless network")
        return errors

    async def fetch(self, call, key):
        raw = await safe_call(call, "request", network_path(key), "operation=read")
        return network_state(key, raw)

    async def write(self, call, old, new):
        path = network_path(old.network)
        other = network_path(old.network[:-2] + ("5g" if old.network.endswith("2g") else "2g"))
        before = await safe_call(call, "request", path, "operation=read")
        unchanged_row("Wireless network", old, network_state(old.network, before))
        changes = {}
        if old.enabled != new.enabled:
            changes["enable"] = "on" if new.enabled else "off"
        if old.hidden != new.hidden:
            changes["hidden"] = "on" if new.hidden else "off"
        if old.ssid != new.ssid:
            changes["ssid"] = new.ssid
        if new.security == "open" and changes != {"enable": "off"}:
            raise ValueError("Open networks can only be disabled")
        if old.security != new.security:
            if "open" in (old.security, new.security) or not before.get("psk_key"):
                raise ValueError("Configure a protected network in the router before changing modes")
            encryption, version = SECURITY[new.security]
            changes.update(encryption=encryption, psk_version=version, psk_cipher="aes")
        peer = await safe_call(call, "request", other, "operation=read")
        await safe_call(call, "request", path, urlencode({"operation": "write", **changes}),
                        retry_session=False)
        verify_settings({**before, **changes}, await safe_call(call, "request", path, "operation=read"))
        verify_settings(peer, await safe_call(call, "request", other, "operation=read"))


SETTINGS = (DHCPServer, Isolation, AccessControl, VPNServer, VPNClient, VPNDevice, BlockedDevice, Network)
