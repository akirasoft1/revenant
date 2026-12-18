"""Environment-driven configuration for the agent sidecar."""
import logging
import os
from dataclasses import dataclass


def _resolve_mongo_uri() -> str:
    """Resolve MONGO_URI, performing the same `${MONGO_PASSWORD}` substitution
    the Node bot's config.js does. The deployed Secret stores the URI with a
    literal `${MONGO_PASSWORD}` placeholder so the password rotates
    independently of the connection string; without this substitution PyMongo
    sees the literal placeholder as the password and authentication fails."""
    uri = os.environ["MONGO_URI"]
    pw = os.environ.get("MONGO_PASSWORD")
    if pw and "${MONGO_PASSWORD}" in uri:
        uri = uri.replace("${MONGO_PASSWORD}", pw)
    return uri


@dataclass(frozen=True)
class Config:
    # gRPC
    grpc_listen_addr: str

    # The LLM the ADK Agent uses. Format follows LiteLlm-style spec:
    #   "gemini-3.8-flash"         -> native ADK Gemini (preferred default)
    #   "gemini/gemini-3.8-flash"  -> same; explicit prefix tolerated
    #   "openai/gpt-6-luna"        -> OpenAI via LiteLlm wrapper
    #   "anthropic/claude-opus-..."-> Anthropic via LiteLlm wrapper
    # Empty/unrecognized values fall back to the default ("gemini-3.8-flash").
    agent_model: str

    # OpenAI key/model are still loaded for backwards compat with anyone
    # setting AGENT_MODEL=openai/...; they aren't consumed when the agent
    # runs on Gemini.
    openai_api_key: str | None
    openai_model: str

    # MongoDB
    mongo_uri: str

    # Sandbox knobs (mirror the spec's ConfigMap)
    sandbox_inline_output_chars: int
    sandbox_wall_clock_seconds: int
    sandbox_per_user_concurrency: int
    sandbox_global_concurrency: int
    sandbox_memory_limit: str
    sandbox_cpu_limit: str
    sandbox_base_image: str
    sandbox_trace_retention_per_user: int
    sandbox_agent_turn_call_budget: int

    # K8s
    k8s_namespace: str

    # OTel
    otlp_endpoint: str | None
    otlp_headers: str | None

    # Dynatrace remote MCP (observability admin path). Both optional: absent =
    # /obs reports "observability backend unavailable" instead of crashing.
    dt_mcp_url: str | None
    dt_platform_token: str | None

    # Star Citizen knowledge MCP (sc-knowledge). Disabled by default so a
    # sidecar deployed before sc-knowledge exists behaves exactly as before.
    # Database for sandbox_executions. NOT the MONGO_URI path (`discord-bot`):
    # the bot reads client.db('discord') (services/MongoService.js).
    mongo_db_name: str = "discord"

    sc_knowledge_enabled: bool = False
    sc_knowledge_url: str = "http://sc-knowledge.discord-article-bot.svc.cluster.local:8080/mcp"

    # Chat circuit breaker behind the Health RPC (see server.ChatCircuitBreaker).
    # Health reports unhealthy after this many consecutive Chat failures, then
    # re-reports healthy after the cooldown to admit one trial Chat. Defaulted
    # (and last) so existing call sites that build a Config explicitly keep
    # working without restating them.
    agent_health_failure_threshold: int = 3
    agent_health_cooldown_seconds: float = 60.0

    # Hard ceiling on one Chat turn, set under the bot's 600s chatDeadlineMs so
    # the sidecar gives up before the bot does (see server._DEFAULT_CHAT_TIMEOUT_SECONDS).
    agent_chat_timeout_seconds: float = 540.0

    # ADK's native google_search built-in on the text agent. Only attached
    # when the model is Gemini-native (LiteLlm models never get it). The
    # stock `google_search` instance is used deliberately: the
    # GoogleSearchTool(bypass_multi_tools_limit=True) variant crashes in
    # google-adk 2.10 (PydanticSerializationError / MockValSer).
    agent_web_search_enabled: bool = True

    # Hangar chat edits (2026-10-09 hangar-chat-edits spec): hangar_fit /
    # hangar_add_ship / hangar_reset, bound per turn to ChatRequest.user_id.
    # HANGAR_API_URL is also the ID-token audience, so it is kept exactly as
    # configured (whitespace stripped only). Edits default ON when the URL is
    # set and can never be on without it.
    hangar_api_url: str | None = None
    hangar_sa_key_path: str = "/var/secrets/hangar/key.json"
    hangar_edits_enabled: bool = False

    # GitHub issue filing (software factory stage 1). Off unless the App
    # settings are complete; the repo is fixed here, never a tool argument.
    # A limit of 0 blocks filing outright.
    github_issues_enabled: bool = False
    github_repo: str = "akirasoft1/revenant"
    github_app_id: str | None = None
    github_app_installation_id: str | None = None
    github_app_private_key_path: str = "/var/secrets/github-app/private-key.pem"
    github_issues_per_user_per_day: int = 3
    github_issues_per_day: int = 10
    github_issues_per_turn: int = 1
    # Minutes a channel can't file after its chat used the private org guides.
    # 0 turns only this off; a turn that used them can never file.
    github_issues_guides_cooldown_minutes: int = 30

    # Per-request bound on one Gemini model call (2026-10-23 incident: a single
    # request on Vertex `global` hung ~534s, ate the whole 540s turn budget and
    # forced the OpenAI fallback). Sent as the request's http_options.timeout
    # (google-genai also forwards it as X-Server-Timeout). None = unbounded.
    # A request that times out before producing a response is retried up to
    # agent_request_timeout_retries times (agent.TimeoutRetryingGemini): the
    # SDK's own retry does not cover the aiohttp transport's TimeoutError.
    agent_request_timeout_seconds: float | None = 300.0
    agent_request_timeout_retries: int = 1

    # Gemini thinking level for the agent's model requests (AGENT_THINKING_LEVEL;
    # 2026-12-09 reasoning eval). None = the model's own default (medium on
    # gemini-3.8-flash, high on gemini-4-*). Unknown values fall back to None so
    # a typo can't 400 every turn; the model still rejects a level it doesn't
    # support (e.g. minimal on gemini-3.8-flash, xhigh on 3.x).
    agent_thinking_level: str | None = None

    # Search model behind the web_search function tool that non-Gemini agent
    # models get (src/web_search_tool.py; ADK's google_search is Gemini-only).
    # The agent model's own vendor runs the search: Anthropic web search for
    # anthropic/* models, OpenAI web search for openai/* models.
    agent_search_model_anthropic: str = "claude-haiku-5-5"
    agent_search_model_openai: str = "gpt-6-luna"

    # SDK-level HTTP retry (agent._gemini_retry_options), from the AGENT_RETRY_*
    # sandbox-config keys. Those keys were never read before (the options were
    # hardcoded); defaults equal the old hardcoded values.
    agent_retry_attempts: int = 4
    agent_retry_initial_delay: float = 0.5
    agent_retry_max_delay: float = 8.0
    agent_retry_exp_base: float = 2.0
    agent_retry_jitter: float = 0.3
    agent_retry_status_codes: tuple[int, ...] = (429, 500, 502, 503, 504)


def _hangar_settings() -> dict:
    raw = (os.environ.get("HANGAR_API_URL") or "").strip()
    url = raw.rstrip("/") or None
    if url and url != raw:
        # One normalized form is both the ID-token audience and the request
        # base; a trailing slash would otherwise make the audience mismatch.
        logging.getLogger(__name__).warning(
            "HANGAR_API_URL %r has a trailing '/'; using %r (audience + request base)", raw, url)
    default = "true" if url else "false"
    flag = os.environ.get("HANGAR_EDITS_ENABLED", default).strip().lower() in ("true", "1", "yes")
    return {
        "hangar_api_url": url,
        "hangar_sa_key_path": os.environ.get("HANGAR_SA_KEY_PATH", "/var/secrets/hangar/key.json"),
        "hangar_edits_enabled": bool(url) and flag,
    }


_DEFAULT_RETRY_STATUS_CODES = (429, 500, 502, 503, 504)


def _float_env(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        logging.getLogger(__name__).warning("%s=%r is not a number; using %s", name, raw, default)
        return default


def _limit_env(name: str, default: int) -> int:
    """Non-negative int; unset or empty -> default; negative or non-numeric -> warn, default."""
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
        if value < 0:
            raise ValueError
    except ValueError:
        logging.getLogger(__name__).warning("%s=%r is not a non-negative integer; using %s", name, raw, default)
        return default
    return value


def _github_settings() -> dict:
    app_id = (os.environ.get("GITHUB_APP_ID") or "").strip() or None
    installation_id = (os.environ.get("GITHUB_APP_INSTALLATION_ID") or "").strip() or None
    enabled = os.environ.get("GITHUB_ISSUES_ENABLED", "false").strip().lower() in ("true", "1", "yes")
    if enabled and not (app_id and installation_id):
        missing = [n for n, v in (("GITHUB_APP_ID", app_id),
                                  ("GITHUB_APP_INSTALLATION_ID", installation_id)) if not v]
        logging.getLogger(__name__).error(
            "GITHUB_ISSUES_ENABLED is true but %s is not set; GitHub issue filing is disabled",
            " and ".join(missing))
        enabled = False
    return {
        "github_issues_enabled": enabled,
        "github_repo": (os.environ.get("GITHUB_REPO") or "").strip() or "akirasoft1/revenant",
        "github_app_id": app_id,
        "github_app_installation_id": installation_id,
        "github_app_private_key_path": (os.environ.get("GITHUB_APP_PRIVATE_KEY_PATH") or "").strip()
        or "/var/secrets/github-app/private-key.pem",
        "github_issues_per_user_per_day": _limit_env("GITHUB_ISSUES_PER_USER_PER_DAY", 3),
        "github_issues_per_day": _limit_env("GITHUB_ISSUES_PER_DAY", 10),
        "github_issues_per_turn": _limit_env("GITHUB_ISSUES_PER_TURN", 1),
        "github_issues_guides_cooldown_minutes": _limit_env("GITHUB_ISSUES_GUIDES_COOLDOWN_MINUTES", 30),
    }


def _request_timeout_settings() -> dict:
    log = logging.getLogger(__name__)
    # Unset -> 300s. Set but empty, zero, negative or non-numeric -> disabled
    # (an explicit "off" is honoured rather than silently becoming 300).
    raw = os.environ.get("AGENT_REQUEST_TIMEOUT_SECONDS")
    if raw is None:
        timeout = 300.0
    else:
        try:
            timeout = float(raw.strip())
        except ValueError:
            if raw.strip():
                log.warning("AGENT_REQUEST_TIMEOUT_SECONDS=%r is not a number; per-request timeout disabled", raw)
            timeout = 0.0
    raw_retries = (os.environ.get("AGENT_REQUEST_TIMEOUT_RETRIES") or "1").strip()
    try:
        retries = int(raw_retries)
        if retries < 0:
            raise ValueError
    except ValueError:
        log.warning("AGENT_REQUEST_TIMEOUT_RETRIES=%r is not a non-negative integer; using 1", raw_retries)
        retries = 1
    return {
        "agent_request_timeout_seconds": timeout if timeout > 0 else None,
        "agent_request_timeout_retries": retries,
    }


def _retry_settings() -> dict:
    log = logging.getLogger(__name__)
    raw_codes = (os.environ.get("AGENT_RETRY_STATUS_CODES") or "").strip()
    codes = _DEFAULT_RETRY_STATUS_CODES
    if raw_codes:
        try:
            codes = tuple(int(c) for c in raw_codes.split(",") if c.strip())
            if not codes:
                raise ValueError
        except ValueError:
            log.warning("AGENT_RETRY_STATUS_CODES=%r is not a comma-separated list of ints; using %s",
                        raw_codes, _DEFAULT_RETRY_STATUS_CODES)
            codes = _DEFAULT_RETRY_STATUS_CODES
    return {
        "agent_retry_attempts": max(1, int(_float_env("AGENT_RETRY_ATTEMPTS", 4))),
        "agent_retry_initial_delay": _float_env("AGENT_RETRY_INITIAL_DELAY", 0.5),
        "agent_retry_max_delay": _float_env("AGENT_RETRY_MAX_DELAY", 8.0),
        "agent_retry_exp_base": _float_env("AGENT_RETRY_EXP_BASE", 2.0),
        "agent_retry_jitter": _float_env("AGENT_RETRY_JITTER", 0.3),
        "agent_retry_status_codes": codes,
    }


_THINKING_LEVELS = ("minimal", "low", "medium", "high", "xhigh")


def _thinking_level() -> str | None:
    raw = (os.environ.get("AGENT_THINKING_LEVEL") or "").strip().lower()
    return raw if raw in _THINKING_LEVELS else None


def load() -> Config:
    return Config(
        **_hangar_settings(),
        **_github_settings(),
        **_request_timeout_settings(),
        **_retry_settings(),
        grpc_listen_addr=os.environ.get("GRPC_LISTEN_ADDR", "0.0.0.0:50051"),
        agent_model=os.environ.get("AGENT_MODEL", "gemini-3.8-flash"),
        openai_api_key=os.environ.get("OPENAI_API_KEY"),
        openai_model=os.environ.get("OPENAI_MODEL", "gpt-6-luna"),
        agent_health_failure_threshold=int(os.environ.get("AGENT_HEALTH_FAILURE_THRESHOLD", "3")),
        agent_health_cooldown_seconds=float(os.environ.get("AGENT_HEALTH_COOLDOWN_SECONDS", "60")),
        agent_chat_timeout_seconds=float(os.environ.get("AGENT_CHAT_TIMEOUT_SECONDS", "540")),
        agent_web_search_enabled=os.environ.get("AGENT_WEB_SEARCH_ENABLED", "true").strip().lower() in ("true", "1", "yes"),
        agent_thinking_level=_thinking_level(),
        agent_search_model_anthropic=os.environ.get("AGENT_SEARCH_MODEL_ANTHROPIC") or "claude-haiku-5-5",
        agent_search_model_openai=os.environ.get("AGENT_SEARCH_MODEL_OPENAI") or "gpt-6-luna",
        mongo_uri=_resolve_mongo_uri(),
        mongo_db_name=os.environ.get("MONGO_DB_NAME") or "discord",
        sandbox_inline_output_chars=int(os.environ.get("SANDBOX_INLINE_OUTPUT_CHARS", "750")),
        sandbox_wall_clock_seconds=int(os.environ.get("SANDBOX_WALL_CLOCK_SECONDS", "300")),
        sandbox_per_user_concurrency=int(os.environ.get("SANDBOX_PER_USER_CONCURRENCY", "2")),
        sandbox_global_concurrency=int(os.environ.get("SANDBOX_GLOBAL_CONCURRENCY", "15")),
        sandbox_memory_limit=os.environ.get("SANDBOX_MEMORY_LIMIT", "2Gi"),
        sandbox_cpu_limit=os.environ.get("SANDBOX_CPU_LIMIT", "2"),
        sandbox_base_image=os.environ["SANDBOX_BASE_IMAGE"],
        sandbox_trace_retention_per_user=int(os.environ.get("SANDBOX_TRACE_RETENTION_PER_USER", "50")),
        sandbox_agent_turn_call_budget=int(os.environ.get("SANDBOX_AGENT_TURN_CALL_BUDGET", "8")),
        k8s_namespace=os.environ.get("K8S_NAMESPACE", "discord-article-bot"),
        otlp_endpoint=os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"),
        otlp_headers=os.environ.get("OTEL_EXPORTER_OTLP_HEADERS"),
        dt_mcp_url=os.environ.get("DT_MCP_URL"),
        dt_platform_token=os.environ.get("DT_PLATFORM_TOKEN"),
        sc_knowledge_enabled=os.environ.get("SC_KNOWLEDGE_ENABLED", "false").strip().lower() in ("true", "1", "yes"),
        sc_knowledge_url=os.environ.get(
            "SC_KNOWLEDGE_URL", "http://sc-knowledge.discord-article-bot.svc.cluster.local:8080/mcp",
        ),
    )
