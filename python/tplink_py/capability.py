"""Provider configuration for Pyvider's capability-composed schema."""
from attrs import define
from pyvider.capabilities import BaseCapability, register_capability

from tplink_py.schema import attributes, option


DEFAULT_TIMEOUT = 30


@define
class RouterConfig:
    host: str = option("Router management URL.")
    password: str = option("Admin password. Supply it through a secret store.", sensitive=True)
    username: str = option("Admin username.", default="admin")
    tls_skip_verify: bool = option("Skip TLS certificate verification.", default=False)
    timeout_seconds: int = option("Request timeout in seconds.", default=DEFAULT_TIMEOUT)


@register_capability("tplink_router")
class RouterCapability(BaseCapability):
    def __init__(self, config=None):
        self.config = config

    @staticmethod
    def get_schema_contribution():
        return attributes(RouterConfig, RouterConfig)
