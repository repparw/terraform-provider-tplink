"""Experimental port-forward resource backed by tplinkrouterc6u."""
from typing import Literal

from attrs import define
from pyvider.resources import BaseResource, ResourceContext, register_resource
from pyvider.schema import PvsSchema, a_str, a_unknown, s_resource

from tplink_py.common import matching_forward, provider, safe_call, unchanged_row
from tplink_py.schema import attributes, choice_errors, option


ForwardProtocol = Literal["TCP", "UDP", "ALL"]


@define
class PortForwardConfig:
    name: str = option("Unique rule name.", replace=True)
    ip: str = option("Destination IPv4 address on the LAN.")
    external_port: str = option("WAN port or ascending start-end range.")
    internal_port: str = option("Single destination port on the LAN.")
    protocol: ForwardProtocol = option("Transport protocol.", ignore_case=True)
    enabled: bool = option("Whether the rule is active.", default=True)


@define
class PortForwardState(PortForwardConfig):
    id: str = option("Unique rule name.", kw_only=True)


def state_from_rule(rule, configured_protocol=None):
    # Preserve the practitioner's protocol spelling on a case-insensitive
    # router. Terraform otherwise rejects a post-apply drift in configured
    # "tcp" vs the router's canonical "TCP".
    protocol = rule.protocol
    if configured_protocol and configured_protocol.upper() == rule.protocol.upper():
        protocol = configured_protocol
    return PortForwardState(
        id=rule.name,
        name=rule.name,
        ip=rule.ipaddr,
        external_port=rule.external_port,
        internal_port=rule.internal_port,
        protocol=protocol,
        enabled=rule.enabled,
    )


async def verified_forward(call, name, expected=None, configured_protocol=None):
    rules = await safe_call(call, "get_ipv4_port_forwards")
    match = matching_forward(rules, name)
    if expected is not None:
        if match is None:
            raise RuntimeError("Port forward missing after router write")
        if not (
            match.ipaddr == expected.ip
            and match.external_port == expected.external_port
            and match.internal_port == expected.internal_port
            and match.protocol.upper() == expected.protocol.upper()
            and match.enabled == expected.enabled
        ):
            raise RuntimeError("Router returned values different from the plan")
    return state_from_rule(
        match, configured_protocol or (expected.protocol if expected else None)
    ) if match else None


async def unchanged_forward(call, previous, *, deleting=False):
    current = await verified_forward(call, previous.name, configured_protocol=previous.protocol)
    return unchanged_row("Port forward", previous, current, deleting=deleting)


@register_resource("tplink_port_forward")
class PortForward(BaseResource):
    config_class = PortForwardConfig
    state_class = PortForwardState

    @classmethod
    def get_schema(cls) -> PvsSchema:
        return s_resource(attributes(cls.state_class, cls.config_class, resource=True))

    async def _validate_config(self, config: PortForwardConfig) -> list[str]:
        errors = choice_errors(config)
        if not config.name.strip():
            errors.append("port forward name is required")
        return errors

    async def _create(self, ctx, base_plan):
        base_plan["id"] = a_unknown(a_str())
        return base_plan, None

    async def _create_apply(self, ctx: ResourceContext):
        cfg = ctx.config
        client = provider()
        async with client.lock:
            call = client.call_locked
            if await verified_forward(call, cfg.name):
                raise RuntimeError(
                    "Existing port forward must be imported instead of created")
            await safe_call(
                call, "add_ipv4_port_forward", cfg.name, cfg.external_port,
                cfg.internal_port, cfg.ip, protocol=cfg.protocol, enable=cfg.enabled,
                retry_session=False)
            return await verified_forward(call, cfg.name, cfg), None

    async def read(self, ctx: ResourceContext):
        if ctx.state is None:
            return None
        return await verified_forward(
            provider().call, ctx.state.name, configured_protocol=ctx.state.protocol)

    async def _update_apply(self, ctx: ResourceContext):
        cfg = ctx.config
        if not ctx.state or cfg.name != ctx.state.name:
            raise RuntimeError(
                "Changing a port-forward name requires replacement")
        client = provider()
        async with client.lock:
            call = client.call_locked
            await unchanged_forward(call, ctx.state)
            await safe_call(
                call, "update_ipv4_port_forward", cfg.name,
                external_port=cfg.external_port, internal_port=cfg.internal_port,
                ipaddr=cfg.ip, protocol=cfg.protocol, enable=cfg.enabled,
                retry_session=False)
            return await verified_forward(call, cfg.name, cfg), None

    async def import_state(self, ctx: ResourceContext, import_id: str):
        state = await verified_forward(provider().call, import_id)
        if state is None:
            raise RuntimeError("Port forward to import does not exist")
        return state

    async def _delete_apply(self, ctx: ResourceContext):
        if ctx.state is None:
            return
        client = provider()
        async with client.lock:
            call = client.call_locked
            if await unchanged_forward(call, ctx.state, deleting=True) is None:
                return
            await safe_call(call, "delete_ipv4_port_forward", ctx.state.name, retry_session=False)
            if await verified_forward(call, ctx.state.name):
                raise RuntimeError("Port forward remained after deletion")
