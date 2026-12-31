"""Session-expiry reauthentication and error-path behavior."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from requests.exceptions import ReadTimeout
from tplinkrouterc6u.common.exception import ClientError, SessionExpired

from tplink_py import TPLinkProvider


@pytest.fixture
def provider_instance():
    p = TPLinkProvider()
    p.router = MagicMock()
    p.router.authorize = MagicMock()
    p._authenticated = False
    p.lock = __import__("asyncio").Lock()
    return p


def _router_with_timeout_then_success(method_name: str, result):
    """Router stub whose first `method_name` call raises a session timeout."""
    router = MagicMock()
    calls = {"n": 0}

    def call_method(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise SessionExpired("expired")
        return result

    setattr(router, method_name, MagicMock(side_effect=call_method))
    return router, calls


def test_reauthorizes_once_on_session_timeout(provider_instance):
    router, calls = _router_with_timeout_then_success("get_ipv4_reservations", [])
    provider_instance.router = router

    async def scenario():
        return await provider_instance.call("get_ipv4_reservations")

    import asyncio
    result = asyncio.run(scenario())

    assert result == []
    assert calls["n"] == 2                      # timed out once, retried once
    assert router.authorize.call_count == 2     # initial + re-auth
    assert provider_instance._authenticated is True


def test_does_not_retry_on_non_timeout_errors(provider_instance):
    router = MagicMock()
    router.get_firmware = MagicMock(
        side_effect=RuntimeError("connection refused"))
    router.authorize = MagicMock()
    provider_instance.router = router
    provider_instance._authenticated = True

    import asyncio
    with pytest.raises(RuntimeError, match="connection refused"):
        asyncio.run(provider_instance.call("get_firmware"))

    assert router.authorize.call_count == 0     # no re-auth attempt


@pytest.mark.parametrize("error", [
    ReadTimeout("HTTPSConnectionPool: Read timed out after request"),
    ClientError("TplinkRouterSG - Response with error; router timeout reached"),
    RuntimeError("errorcode timeout"),
    ClientError("errorcode timeout"),
])
def test_never_replays_uncertain_timeouts(provider_instance, error):
    """Transport errors and generic timeouts cannot prove no write occurred."""
    router = MagicMock()
    router.add_ipv4_port_forward.side_effect = error
    provider_instance.router = router
    provider_instance._authenticated = True

    import asyncio
    expected = ClientError if isinstance(error, ReadTimeout) else type(error)
    with pytest.raises(expected):
        asyncio.run(provider_instance.call("add_ipv4_port_forward", "test"))

    assert router.add_ipv4_port_forward.call_count == 1
    router.authorize.assert_not_called()


@pytest.mark.parametrize("retry, attempts", [(True, 2), (False, 1)])
def test_expiry_leaves_session_invalid_after_last_attempt(provider_instance, retry, attempts):
    import asyncio

    router = provider_instance.router
    router.get_firmware.side_effect = SessionExpired("expired")
    with pytest.raises(SessionExpired):
        asyncio.run(provider_instance.call("get_firmware", retry_session=retry))
    assert router.get_firmware.call_count == router.authorize.call_count == attempts
    assert not provider_instance._authenticated


def test_failed_login_stops_queued_reads(provider_instance):
    import asyncio
    from tplink_py.common import safe_call
    from tplink_py.wireless import request

    router = provider_instance.router
    router.authorize.side_effect = RuntimeError("private response")

    async def scenario():
        call = provider_instance.call
        return await asyncio.gather(
            call("get_firmware"), safe_call(call, "get_status"), request(call, "5g"),
            return_exceptions=True,
        )

    errors = asyncio.run(scenario())
    router.authorize.assert_called_once()
    router.get_firmware.assert_not_called()
    router.get_status.assert_not_called()
    router.request.assert_not_called()
    for error in errors:
        assert "Router login failed" in str(error)
        assert "private response" not in str(error)
        assert error.__context__ is None


def test_failed_session_renewal_stops_until_reconfigured(provider_instance):
    import asyncio
    from types import SimpleNamespace
    from tplink_py.common import RouterLoginError

    router = provider_instance.router
    router.get_firmware.side_effect = SessionExpired("expired")
    router.authorize.side_effect = RuntimeError("rejected")
    provider_instance._authenticated = True
    replacement = MagicMock()
    replacement.get_firmware.return_value = "ok"

    async def scenario():
        for _ in range(2):
            with pytest.raises(RouterLoginError):
                await provider_instance.call("get_firmware")
        router.get_firmware.assert_called_once()
        router.authorize.assert_called_once()
        config = SimpleNamespace(host="http://mock.invalid", password="mock", username="admin",
                                 tls_skip_verify=False, timeout_seconds=30)
        with patch("tplink_py.TplinkRouterSG", return_value=replacement):
            await provider_instance.configure(config)
        replacement.authorize.assert_not_called()
        assert await provider_instance.call("get_firmware") == "ok"
        replacement.authorize.assert_called_once()

    asyncio.run(scenario())


def test_close_does_not_log_back_in_after_expiry(provider_instance):
    import asyncio

    router = provider_instance.router
    provider_instance._authenticated = True

    async def scenario():
        async with provider_instance.lock:
            closing = asyncio.create_task(provider_instance.close())
            await asyncio.sleep(0)  # Let close queue behind the in-flight request.
            provider_instance._authenticated = False
        await closing

    asyncio.run(scenario())
    router.authorize.assert_not_called()
    router.logout.assert_not_called()
    assert provider_instance.router is None
