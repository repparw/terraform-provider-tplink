"""Python-only TP-Link provider.

Register the Pyvider components on import. All real router calls use the
existing tplinkrouterc6u protocol implementation, never a second Go client.
"""
import asyncio
import os

from tplinkrouterc6u.common.exception import ClientError, SessionExpired

from pyvider.providers import BaseProvider, ProviderMetadata, register_provider
from tplinkrouterc6u import TplinkRouterSG

from tplink_py import firmware, observations, port_forward, settings, wireless  # noqa: F401
from tplink_py.capability import DEFAULT_TIMEOUT
from tplink_py.common import RouterLoginError


@register_provider("tplink")
class TPLinkProvider(BaseProvider):
    def __init__(self):
        super().__init__(
            metadata=ProviderMetadata(
                name="tplink", version=os.environ.get("PYVIDER_PROVIDER_VERSION", "0.0.0"), protocol_version="6"))
        self.router = None
        self.lock = asyncio.Lock()
        self._authenticated = False
        self._login_failed = False

    # Pyvider 0.8.x composes the schema from registered capabilities.
    # RouterCapability provides the host, username and password attributes.

    async def configure(self, config):
        await super().configure(config)
        # This POC intentionally selects SG explicitly until passive-first
        # discovery is upstream. Never call the legacy get_client() detector.
        router = TplinkRouterSG(
            config.host, config.password,
            username=config.username,
            verify_ssl=not bool(config.tls_skip_verify),
            timeout=int(config.timeout_seconds or DEFAULT_TIMEOUT))
        # Do not evict a router GUI session merely for Terraform configure.
        # Authorize only when the first read/write actually needs the router.
        self.router = router
        self._authenticated = False
        self._login_failed = False

    async def _authorize(self):
        # Called under the session lock. A rejected login must not cause
        # every queued resource to make another attempt and lock the router.
        if not self._login_failed:
            try:
                await asyncio.to_thread(self.router.authorize)
            except Exception:
                self._login_failed = True
            else:
                self._authenticated = True
                return
        raise RouterLoginError()

    async def call(self, method, *args, **kwargs):
        """Serialize use of the single router session across parallel resources."""
        async with self.lock:
            return await self.call_locked(method, *args, **kwargs)

    async def call_locked(self, method, *args, retry_session=True, **kwargs):
        """Caller holds the session lock across a single call or a read/write/read."""
        if self.router is None:
            raise RuntimeError("TP-Link provider has not been configured")
        # Only reads can retry once. Mutations pass retry_session=False
        # because expiry may occur during the client's internal read-back.
        while True:
            if not self._authenticated:
                await self._authorize()
            try:
                return await asyncio.to_thread(
                    getattr(self.router, method), *args, **kwargs)
            except SessionExpired:
                self._authenticated = False
                if retry_session:
                    retry_session = False
                    continue
                error = SessionExpired("Router session expired. Refresh before retrying.")
            except ClientError:
                error = ClientError(f"Router operation {method} failed. Refresh before retrying.")
            # The client may include raw responses. Leave the handler so the
            # original exception cannot surface through __context__.
            raise error

    async def close(self):
        if self.router is not None:
            try:
                if self._authenticated:
                    async with self.lock:
                        await asyncio.to_thread(self.router.logout)
            finally:
                self.router = None
                self._authenticated = False


def main():
    from pyvider.cli import main as pyvider_main
    pyvider_main()
