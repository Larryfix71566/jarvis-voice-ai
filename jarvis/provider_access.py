"""Billing checks shared by route selection, client construction and dispatch.

Mode flags can tighten the policy. No flag, credential or gateway can opt
a subscription provider back into per-token inference.
"""
from __future__ import annotations

import os
import hashlib
import json
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar

import yaml
from urllib.parse import urlsplit

ACCESS_MODE_ENV = "JARVIS_LLM_ACCESS_MODE"
SUBSCRIPTION_ROUTES = frozenset({"subscription", "codex_subscription", "kimi_subscription", "local"})
_api_request = ContextVar("authorized_api_request", default=None)

# WS-40 covers the three subscriptions and the separately retired DeepSeek API.
RETIRED_API_PROVIDERS = frozenset({"anthropic", "openai", "moonshot", "deepseek"})
RETIRED_API_DOMAINS = ("anthropic.com", "openai.com", "moonshot.ai", "moonshot.cn",
                       "kimi.com", "kimi.ai", "deepseek.com", "openai.azure.com",
                       "claude.ai", "claude.com", "chatgpt.com")
# OpenRouter (and any gateway) slugs are vendor/model. A retired vendor's
# model is refused even through a gateway that is otherwise allowed.
RETIRED_MODEL_VENDORS = RETIRED_API_PROVIDERS | {"moonshotai", "kimi", "claude", "codex", "chatgpt",
                                                 "azure_openai", "azure-openai"}


class ProviderAccessError(ValueError):
    """A payload-free refusal before inference client construction."""


def _retired_host(base_url) -> bool:
    if not isinstance(base_url, str) or not base_url:
        return False
    try:
        host = (urlsplit(base_url.strip()).hostname or "").encode("idna").decode().lower().rstrip(".")
    except ValueError:
        return True  # An unparseable destination is never proven safe.
    return any(host == domain or host.endswith("." + domain) for domain in RETIRED_API_DOMAINS)


def retired_model(model) -> bool:
    """True for a gateway slug naming a retired vendor (anthropic/..., openai/...)."""
    if not isinstance(model, str):
        return False
    name = model.strip().casefold().lstrip("~")
    # A gateway preset, auto router or fallback pool is not a fixed vendor.
    if "@" in name or name.startswith(("openrouter/", "auto/")) or name.split(":", 1)[0] == "auto":
        return True
    parts = [part.strip() for part in name.split("/")]
    if any(part in RETIRED_MODEL_VENDORS for part in parts):
        return True
    bare = parts[-1].split(":", 1)[0]
    return (bare.startswith(("claude-", "gpt-", "chatgpt-", "codex-", "kimi-",
                             "moonshot-", "deepseek-", "o1-", "o3-", "o4-"))
            or bare in {"o1", "o3", "o4"})


def require_not_retired(*, provider=None, base_url=None, model=None) -> None:
    """Refuse a pay-per-token call to a subscription vendor, in every mode."""
    if (isinstance(provider, str) and provider.strip().casefold() in RETIRED_MODEL_VENDORS) \
            or _retired_host(base_url) or retired_model(model):
        raise ProviderAccessError(
            "Anthropic, OpenAI, Kimi and DeepSeek APIs are retired; use the subscription "
            "routes. No paid API call was made."
        )


def access_mode(environ: Mapping[str, str] | None = None) -> str:
    mode = (os.environ.get(ACCESS_MODE_ENV, "legacy") if environ is None
            else environ.get(ACCESS_MODE_ENV, "legacy"))
    if mode not in {"legacy", "subscription_only", "direct_apis_disabled"}:
        raise ProviderAccessError("invalid LLM access mode; inference is unavailable")
    return mode


def subscription_only(environ: Mapping[str, str] | None = None) -> bool:
    return access_mode(environ) == "subscription_only"


def selective_api_policy(mode: str | None = None) -> bool:
    return access_mode() == "direct_apis_disabled" or (
        mode is not None and access_mode({ACCESS_MODE_ENV: mode}) == "direct_apis_disabled")


def _endpoint_identity(base_url):
    """Exact HTTPS destination; no aliases, redirect hints or URL credentials."""
    if not isinstance(base_url, str) or any(ord(c) <= 32 for c in base_url):
        return None
    try:
        url = urlsplit(base_url)
        if (url.scheme != "https" or not url.hostname or url.netloc != url.hostname
                or url.query or url.fragment or "%" in url.path
                or any(segment in {".", ".."} for segment in url.path.split("/"))):
            return None
        return url.hostname, url.path.removesuffix("/")
    except ValueError:
        return None


def _eligible_api_endpoint(provider, base_url) -> bool:
    # This fixed, human-owned file is identity authority. Model profiles,
    # caller registry overrides and an OpenAI-compatible SDK are not.
    if provider in RETIRED_API_PROVIDERS:
        return False
    if provider in {None, "saygm"}:
        from jarvis.saygm import validate_endpoint, SayGMError
        try:
            validate_endpoint(base_url)
            return True
        except SayGMError:
            pass
    identity = _endpoint_identity(base_url)
    if identity is None:
        return False
    host, _ = identity
    if _retired_host(base_url):
        return False
    try:
        from jarvis.agents.upgrade_agent import DEFAULT_PROFILES_PATH, load_registry_layers
        # Explicit protected location wins over JARVIS_UPGRADE_MODELS. Reuse
        # the single validated loader; never parse a second endpoint registry.
        endpoints = load_registry_layers(DEFAULT_PROFILES_PATH)["endpoints"]
        if not isinstance(endpoints, dict):
            return False
        matches = {entry.get("provider") for entry in endpoints.values()
                   if isinstance(entry, dict) and entry.get("kind", "api") == "api"
                   and _endpoint_identity(entry.get("base_url")) == identity
                   and isinstance(entry.get("provider"), str)}
        # Ambiguous identity fails closed, even if one label appears eligible.
        return (len(matches) == 1 and not matches & RETIRED_API_PROVIDERS
                and (provider is None or provider in matches))
    except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError):
        return False


def require_api_access(mode: str | None = None, *, provider=None, base_url=None) -> None:
    """Guard API destinations; protocol compatibility grants no billing permission."""
    require_not_retired(provider=provider, base_url=base_url)
    if subscription_only() or (mode is not None and subscription_only({ACCESS_MODE_ENV: mode})):
        raise ProviderAccessError(
            "subscription-only mode prohibits LLM API inference; no paid fallback was used"
        )
    # A missing destination lets the SDK choose a default paid endpoint.
    if not isinstance(base_url, str) or not base_url.strip():
        raise ProviderAccessError("API access needs an explicit non-retired endpoint")
    if selective_api_policy(mode) and not _eligible_api_endpoint(provider, base_url):
        raise ProviderAccessError(
            "direct OpenAI/Anthropic APIs are disabled; other APIs require a recognized endpoint identity"
        )


def _request_digest(arguments):
    try:
        return hashlib.sha256(json.dumps(arguments, sort_keys=True, ensure_ascii=True,
            allow_nan=False, separators=(",", ":")).encode()).digest()
    except (TypeError, ValueError, RecursionError):
        raise ProviderAccessError("unverifiable API request payload") from None


@contextmanager
def validated_api_request(resolved, policy, arguments):
    """Scope one already privacy-validated payload; never a route/source grant."""
    if resolved.route.name in SUBSCRIPTION_ROUTES:
        yield
        return
    # Recheck immediately before dispatch, including injected clients and
    # access-mode changes while awaiting admission.
    require_api_access(provider=resolved.provider, base_url=resolved.base_url)
    require_not_retired(provider=resolved.route.upstream_provider, model=resolved.identity)
    require_not_retired(model=resolved.model)
    _check_request_selectors(arguments)
    if not selective_api_policy():
        yield
        return
    from jarvis.privacy_policy import DataPolicy, assert_route_allowed
    if type(policy) is not DataPolicy:
        raise ProviderAccessError("API request requires a validated source policy")
    assert_route_allowed(resolved.route, policy)
    # Only catalog-verified SAYGM can carry confidential data. A forged route
    # privacy label cannot promote another API or permit local-only content.
    if policy.level != "approved_external" and not (
        resolved.route.name == "saygm" and resolved.provider == "saygm"
        and policy.level == "confidential"
    ):
        raise ProviderAccessError("API route cannot carry this protected source policy")
    admission = {"endpoint": resolved.base_url.rstrip("/"),
                 "digest": _request_digest(arguments), "active": True, "used": False}
    token = _api_request.set(admission)
    try:
        yield
    finally:
        # Copied ContextVars in child tasks must not keep authority alive.
        admission["active"] = False
        _api_request.reset(token)


def _check_request_selectors(arguments):
    model = arguments.get("model")
    if not isinstance(model, str) or not model.strip():
        raise ProviderAccessError("An explicit API model is required")
    require_not_retired(model=model)
    # OpenAI-compatible SDKs merge extra_body after our model was selected.
    # Never let a second selector or a gateway fallback escape that check.
    extra = arguments.get("extra_body")
    selectors = {"models", "route", "provider", "fallbacks", "preset", "transforms", "plugins"}
    if selectors.intersection(arguments) or (extra is not None and (
            not isinstance(extra, Mapping) or (selectors | {"model"}).intersection(extra))):
        raise ProviderAccessError("API request cannot override routing or add a fallback")


def require_api_request(arguments, *, provider=None, base_url=None):
    require_api_access(provider=provider, base_url=base_url)
    _check_request_selectors(arguments)
    if selective_api_policy():
        admission = _api_request.get()
        if (admission is None or not admission["active"] or admission["used"]
                or admission["endpoint"] != base_url.rstrip("/")
                or admission["digest"] != _request_digest(arguments)):
            raise ProviderAccessError("API request lacks exact validated source-policy admission")
        admission["used"] = True


def require_route_access(route: str, *, fallback_routes=(), provider=None,
                         base_url=None, model=None, identity=None, upstream=None, resolved=False) -> None:
    if subscription_only() and (
        route not in SUBSCRIPTION_ROUTES or fallback_routes
    ):
        raise ProviderAccessError(
            "subscription-only mode requires a subscription/local route with no fallback"
        )
    if any(name not in SUBSCRIPTION_ROUTES for name in fallback_routes):
        raise ProviderAccessError("Paid API fallback is prohibited")
    if selective_api_policy():
        if fallback_routes or route not in SUBSCRIPTION_ROUTES | {"direct_api", "saygm"}:
            raise ProviderAccessError("direct OpenAI/Anthropic APIs are disabled; implicit fallback is prohibited")
    if resolved and route in {"direct_api", "saygm"}:
        require_api_access(provider=provider, base_url=base_url)
        require_not_retired(model=model)
        require_not_retired(provider=upstream, model=identity)


def require_voice_readiness(mode: str | None = None, *, base_url=None, model=None) -> None:
    """Never instantiate an API voice client while native voice is unverified."""
    if subscription_only() or (mode is not None and subscription_only({ACCESS_MODE_ENV: mode})):
        raise ProviderAccessError(
            "subscription voice streaming and tools are not verified; voice is unavailable "
            "and no API fallback was used"
        )
    if selective_api_policy(mode):
        raise ProviderAccessError(
            "voice requires an eligible full-context route; direct OpenAI/Anthropic APIs are disabled and no fallback was used"
        )
    require_api_access(mode, base_url=base_url)
    _check_request_selectors({"model": model})


SUBSCRIPTION_RUNTIME_FLAGS = ("JARVIS_MODEL_ROUTING_ENABLED", "JARVIS_SUBSCRIPTION_TEXT_ENABLED")


def missing_subscription_runtime_flags(environ: Mapping[str, str] | None = None) -> list[str]:
    env = os.environ if environ is None else environ
    return [name for name in SUBSCRIPTION_RUNTIME_FLAGS if env.get(name) != "1"]


def require_subscription_runtime(environ: Mapping[str, str] | None = None) -> None:
    """Larry 2026-11-23: models run only on subscription routes. Refuse to start
    loudly, naming the settings, rather than run without a usable model path."""
    missing = missing_subscription_runtime_flags(environ)
    if missing:
        raise ProviderAccessError(
            "Mortimer runs its models only on the Claude/Codex/Kimi subscriptions; set "
            + " and ".join(f"{name}=1" for name in missing)
            + " in .env. The paid Anthropic, OpenAI, Kimi and DeepSeek APIs are retired."
        )
