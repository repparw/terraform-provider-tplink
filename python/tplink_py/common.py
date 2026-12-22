"""Shared runtime helpers with no router-specific protocol duplication."""


from pyvider.exceptions import ProviderError


class RouterLoginError(ProviderError):
    """Only expose fixed text. SG errors may include raw response bodies."""

    def __init__(self):
        super().__init__(
            "Router login failed. Further login attempts are disabled for this configuration. "
            "Check connectivity, credentials and router lockout status before retrying.",
            context={"terraform.summary": "Router login failed"},
        )


def provider():
    from pyvider.hub import hub
    instance = hub.get_component("singleton", "provider")
    if instance is None:
        raise RuntimeError("TP-Link provider has not been configured")
    return instance


def matching_forward(rules, name):
    """Select a uniquely named forward, failing closed on duplicates."""
    matches = [rule for rule in rules if rule.name == name]
    if len(matches) > 1:
        raise RuntimeError("ambiguous duplicate port-forward name; refusing write")
    return matches[0] if matches else None


async def safe_call(call, method, *args, **kwargs):
    try:
        return await call(method, *args, **kwargs)
    except RouterLoginError:
        raise
    except Exception:
        raise RuntimeError(f"Router operation {method} failed. Refresh before retrying.") from None
