"""Profile-aware Honcho reads, and confirmed writes, for the Hermes desktop plugin."""

from __future__ import annotations

import asyncio
import copy
import datetime as dt
import hashlib
import importlib.metadata
import inspect
import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable, Literal, cast
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

router = APIRouter()

PLUGIN_VERSION = "0.7.0"
REQUEST_TIMEOUT_SECONDS = 20
UPLOAD_TIMEOUT_SECONDS = 120
UPLOAD_TICKET_TTL_SECONDS = 120
HONCHO_DEFAULT_MAX_FILE_SIZE = 5_242_880
SUPPORTED_UPLOAD_TYPES = {"application/json", "application/pdf"}
_upload_ticket_lock = threading.Lock()
_upload_tickets: dict[str, dict[str, Any]] = {}
_correction_tickets: dict[str, dict[str, Any]] = {}
_settings_tickets: dict[str, dict[str, Any]] = {}


def _store_upload_ticket(payload: dict[str, Any]) -> str:
    now = time.time()
    token = secrets.token_urlsafe(24)
    with _upload_ticket_lock:
        expired = [
            key
            for key, candidate in _upload_tickets.items()
            if float(candidate.get("expires_at", 0)) <= now
        ]
        for key in expired:
            _upload_tickets.pop(key, None)
        _upload_tickets[token] = payload
    return token


def _take_upload_ticket(token: str) -> dict[str, Any] | None:
    with _upload_ticket_lock:
        payload = _upload_tickets.pop(token, None)
    if payload is None or float(payload.get("expires_at", 0)) <= time.time():
        return None
    return payload


class SnapshotRequest(BaseModel):
    """Desktop context needed to resolve the same Honcho session as Hermes."""

    model_config = ConfigDict(extra="forbid")

    profile: str | None = Field(default=None, max_length=128)
    focused_profile: str | None = Field(default=None, max_length=128)
    connection_id: str | None = Field(default=None, max_length=256)
    focused_connection_id: str | None = Field(default=None, max_length=256)
    runtime_session_id: str | None = Field(default=None, max_length=256)
    stored_session_id: str | None = Field(default=None, max_length=256)
    cwd: str | None = Field(default=None, max_length=4096)
    session_title: str | None = Field(default=None, max_length=512)
    session_title_source: str | None = Field(default=None, max_length=64)
    gateway_session_key: str | None = Field(default=None, max_length=512)


class MessagesRequest(SnapshotRequest):
    """A bounded page of messages for the resolved focused session."""

    page: int = Field(default=1, ge=1, le=10_000)
    size: int = Field(default=25, ge=1, le=100)


class ConclusionsRequest(SnapshotRequest):
    """A bounded page of AI-observer conclusions about the configured user."""

    scope: Literal["current", "all"] = "current"
    page: int = Field(default=1, ge=1, le=10_000)
    size: int = Field(default=25, ge=1, le=100)


class ContextRequest(SnapshotRequest):
    """A focused context preview using the installed Honcho context APIs."""

    target_peer: str | None = Field(default=None, max_length=256)
    token_budget: int = Field(default=2048, ge=256, le=32_000)


class SearchRequest(SnapshotRequest):
    """A bounded, explicitly triggered Honcho message search."""

    scope: Literal["session", "peer", "workspace", "honcho"] = "session"
    scope_id: str | None = Field(default=None, min_length=1, max_length=256)
    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=20, ge=1, le=100)

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("query must not be blank")
        return cleaned


class ScopesRequest(SnapshotRequest):
    """A bounded page of existing Honcho visibility scopes."""

    page: int = Field(default=1, ge=1, le=10_000)
    size: int = Field(default=25, ge=1, le=100)


class ConclusionSearchRequest(SnapshotRequest):
    query: str = Field(min_length=1, max_length=2000)
    scope: Literal["current", "all"] = "current"
    limit: int = Field(default=20, ge=1, le=50)

    @field_validator("query")
    @classmethod
    def nonblank_query(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("query must not be blank")
        return value.strip()


class ConclusionDetailRequest(SnapshotRequest):
    conclusion_id: str = Field(min_length=1, max_length=256, pattern=r"^[^\s/\\]+$")


class AskRequest(SnapshotRequest):
    query: str = Field(min_length=1, max_length=2000)
    scope: Literal["session", "workspace"] = "session"
    reasoning_level: Literal["minimal", "low", "medium", "high"] = "low"
    include_evidence: bool = False

    @field_validator("query")
    @classmethod
    def nonblank_query(cls, value: str) -> str:
        return ConclusionSearchRequest.nonblank_query(value)


class CorrectionTicketRequest(SnapshotRequest):
    content: str = Field(min_length=1, max_length=4000)
    source_conclusion_id: str | None = Field(default=None, min_length=1, max_length=256, pattern=r"^[^\s/\\]+$")

    @field_validator("content")
    @classmethod
    def nonblank_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("A corrective fact is required.")
        return value.strip()


class CorrectionRequest(SnapshotRequest):
    ticket: str = Field(min_length=1, max_length=128)


class ActivityRequest(SnapshotRequest):
    """Queue and reasoning activity for the focused Honcho session."""


class InstructionsRequest(SnapshotRequest):
    """Custom instructions in effect for the focused Honcho session."""


class SessionSettingsRequest(SnapshotRequest):
    """What Honcho learns from new messages in the focused Honcho session."""


# Honcho resource names (RESOURCE_NAME_PATTERN in its API schemas).
PEER_ID_PATTERN = r"^[A-Za-z0-9_-]{1,512}$"
MAX_SETTINGS_PEERS = 20


class PeerObservationChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observe_me: Literal["on", "off"] | None = None
    observe_others: Literal["on", "off"] | None = None


class SessionSettingsTicketRequest(SnapshotRequest):
    """Changes the user reviewed, bound to the settings revision they saw."""

    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    learning: dict[Literal["reasoning", "summary", "dream", "peer_card"], Literal["inherit", "on", "off"]] = Field(default_factory=dict)
    observation: dict[str, PeerObservationChange] = Field(default_factory=dict, max_length=MAX_SETTINGS_PEERS)

    @field_validator("observation")
    @classmethod
    def valid_peer_changes(cls, value: dict[str, PeerObservationChange]) -> dict[str, PeerObservationChange]:
        for peer_id, change in value.items():
            if not re.fullmatch(PEER_ID_PATTERN, peer_id):
                raise ValueError("Peer IDs contain only letters, digits, hyphens and underscores.")
            if change.observe_me is None and change.observe_others is None:
                raise ValueError("Each peer change must set observe_me or observe_others.")
        return value

    def has_changes(self) -> bool:
        return bool(self.learning or self.observation)


class SessionSettingsSaveRequest(SnapshotRequest):
    ticket: str = Field(min_length=1, max_length=128)


class UploadTicketRequest(SnapshotRequest):
    """A confirmed local file selection bound to the focused Honcho session."""

    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=127)
    size: int = Field(ge=1)
    source_kind: Literal["file", "text"]

    @field_validator("filename")
    @classmethod
    def validate_filename(cls, value: str) -> str:
        cleaned = value.strip()
        forbidden = ("/", "\\", "\x00", "\r", "\n")
        if not cleaned or any(character in cleaned for character in forbidden):
            raise ValueError("filename must be a plain local filename")
        return cleaned

    @field_validator("content_type")
    @classmethod
    def normalize_content_type(cls, value: str) -> str:
        return value.split(";", 1)[0].strip().lower()


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=dt.timezone.utc)
        return value.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value)


def _safe_endpoint(base_url: str | None, environment: str) -> str:
    """Return useful endpoint provenance without credentials or query values."""

    if not base_url:
        return f"Honcho Cloud ({environment})"
    try:
        parsed = urlsplit(base_url)
        host = parsed.hostname or "custom endpoint"
        if ":" in host:
            host = f"[{host}]"
        if parsed.port:
            host = f"{host}:{parsed.port}"
        path = parsed.path.rstrip("/")
        return f"{parsed.scheme or 'http'}://{host}{path}"
    except (TypeError, ValueError):
        return "custom endpoint"


_BEARER_RE = re.compile(r"(?i)(?:bearer|basic)\s+[a-z0-9._~+/=-]+")
_SECRET_ASSIGNMENT_RE = re.compile(
    r'''(?i)(["']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|secret|authorization)["']?\s*[:=]\s*)(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;}&]+)'''
)
_SECRET_QUERY_RE = re.compile(
    r"(?i)(api[_-]?key|access[_-]?token|token|secret)=([^&\s]+)"
)
_URL_USERINFO_RE = re.compile(r"(https?://)[^/@\s]+@", re.IGNORECASE)
_SECRET_KEY_RE = re.compile(
    r"(?i)(api[_-]?key|access[_-]?token|authorization|bearer|cookie|password|secret|token)"
)
MAX_MESSAGE_CONTENT_CHARS = 25_000
MAX_METADATA_STRING_CHARS = 2_000


def _redact_text(value: str, *, limit: int) -> str:
    message = value.replace("\x00", "")
    message = _BEARER_RE.sub("Bearer [redacted]", message)
    message = _SECRET_QUERY_RE.sub(lambda m: f"{m.group(1)}=[redacted]", message)
    message = _URL_USERINFO_RE.sub(r"\1[redacted]@", message)
    message = _SECRET_ASSIGNMENT_RE.sub(lambda m: f"{m.group(1)}[redacted]", message)
    return message[:limit]


def _safe_json(value: Any, *, depth: int = 0) -> Any:
    """Return a bounded JSON-compatible value with credential fields redacted."""

    if depth >= 5:
        return "[truncated]"
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for raw_key, item in list(value.items())[:100]:
            key = str(raw_key)[:128]
            result[key] = (
                "[redacted]"
                if _SECRET_KEY_RE.search(key)
                else _safe_json(item, depth=depth + 1)
            )
        return result
    if isinstance(value, (list, tuple)):
        return [_safe_json(item, depth=depth + 1) for item in list(value)[:100]]
    if isinstance(value, str):
        return _redact_text(value, limit=MAX_METADATA_STRING_CHARS)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _redact_text(str(value), limit=MAX_METADATA_STRING_CHARS)


def _safe_error(exc: BaseException) -> str:
    """Bound and redact SDK/network errors before returning them to the UI."""

    message = str(exc).replace("\n", " ").replace("\r", " ")
    return _redact_text(message, limit=240) or exc.__class__.__name__


def _queue_payload(status: Any) -> dict[str, int]:
    return {
        "total": int(getattr(status, "total_work_units", 0) or 0),
        "completed": int(getattr(status, "completed_work_units", 0) or 0),
        "in_progress": int(getattr(status, "in_progress_work_units", 0) or 0),
        "pending": int(getattr(status, "pending_work_units", 0) or 0),
    }


def _verify_existing_workspace(client: Any, workspace_id: str) -> bool:
    """Verify a workspace through the SDK's non-creating list operation.

    honcho-ai 2.2.0 calls a workspace get-or-create preflight from ordinary
    scoped reads. Listing workspaces is the one public operation that does not.
    After an exact match, mark this client as already verified so later reads
    skip that mutating preflight. Unknown SDK shapes fail closed.
    """

    list_workspaces = getattr(client, "workspaces", None)
    if not callable(list_workspaces):
        raise RuntimeError(
            "Installed honcho-ai cannot verify an existing workspace without creating it."
        )

    try:
        page = list_workspaces(filters={"id": workspace_id}, page=1, size=1)
    except ValidationError:
        # The SDK rejected a healthy response (see _raw_list_page). Read the
        # same non-creating list without its models.
        items = _raw_list_page(client, WORKSPACES_LIST_PATH, {"id": workspace_id})["items"]
        found = any(isinstance(item, dict) and item.get("id") == workspace_id for item in items)
    else:
        items = getattr(page, "items", None)
        if not isinstance(items, list):
            raise RuntimeError("Honcho returned a malformed workspace list response.")
        found = any(
            (item if isinstance(item, str) else getattr(item, "id", None)) == workspace_id
            for item in items
        )
    if not found:
        return False

    if hasattr(client, "_workspace_ensured"):
        client._workspace_ensured = True
    elif callable(getattr(client, "_ensure_workspace", None)):
        raise RuntimeError(
            "Installed honcho-ai workspace reads cannot be made safely in read-only mode."
        )
    return True


# ── Hermes's Honcho provider ────────────────────────────────────────────────
#
# Two provider generations are in use, and each profile can run either:
#
# - hermes-plugin-honcho 1.2.0 and older carry a session strategy, a sessions
#   map, recall/write settings and observation flags. `resolve_session_name()`
#   takes the chat's cwd, title, session id and gateway key. The AI peer
#   observes the user, so memory of the user is the AI peer's view of them.
# - 1.3.0 and newer (honcho.json schema 2) map one Honcho session to each
#   Hermes chat, named from the Hermes session id, and `resolve_session_name()`
#   takes only that id. Every peer observes only itself, so memory of the user
#   is the user's own view. Recall is `auto_recall` at a reasoning level and
#   cadence.
#
# Detect the generation from the config object itself, never from a version
# string: a profile's provider is whatever its own plugins directory holds.


def _provider_maps_per_chat(config: Any) -> bool:
    """True for providers that map one Honcho session to each Hermes chat."""
    return not hasattr(config, "session_strategy")


def _accepted_kwargs(operation: Callable[..., Any], candidates: dict[str, Any]) -> dict[str, Any]:
    """The candidates `operation` accepts, so a narrower signature never raises."""
    try:
        parameters = inspect.signature(operation).parameters
    except (TypeError, ValueError):
        return candidates
    if any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()):
        return candidates
    return {name: value for name, value in candidates.items() if name in parameters}


def _resolve_session_name(
    config: Any,
    *,
    cwd: str | None,
    title: str | None,
    title_source: str | None,
    session_id: str | None,
    gateway_key: str | None,
) -> str | None:
    """The Honcho session Hermes's provider uses for the focused chat.

    An empty draft has no Hermes session id. Per-chat providers have no
    session for it yet, and older providers must not fall back to the serve
    process's cwd, so neither resolver is called without chat identity.
    """

    if _provider_maps_per_chat(config):
        if not session_id:
            return None
        candidates: dict[str, Any] = {"session_id": session_id}
    else:
        if not any((cwd, title, session_id, gateway_key)) and getattr(config, "session_strategy", None) != "global":
            return None
        candidates = {
            "cwd": cwd,
            "session_title": title,
            "session_title_source": title_source,
            "session_id": session_id,
            "gateway_session_key": gateway_key,
        }
    resolver = getattr(config, "resolve_session_name", None)
    if not callable(resolver):
        raise RuntimeError("Hermes's Honcho provider cannot name the chat's Honcho session.")
    name = resolver(**_accepted_kwargs(resolver, candidates))
    return _clean(name) if isinstance(name, str) else None


def _mapping_source(
    config: Any,
    *,
    cwd: str | None,
    title: str | None,
    title_source: str | None,
    session_id: str | None,
    gateway_key: str | None,
) -> str | None:
    if _provider_maps_per_chat(config):
        return "Hermes session" if session_id else None
    strategy = getattr(config, "session_strategy", None)
    if gateway_key:
        return "gateway session"
    if strategy == "per-session" and session_id:
        return "Hermes session"
    sessions = getattr(config, "sessions", None)
    if cwd and isinstance(sessions, dict) and sessions.get(cwd):
        return "directory override"
    if title and title_source not in {"derived", "llm"}:
        return "explicit title"
    if strategy == "per-repo":
        return "Git repository"
    if strategy in {"per-directory", "per-session"}:
        return "working directory"
    return "workspace"


def _memory_relationship(config: Any) -> tuple[str | None, str | None]:
    """(observer, observed): whose view of the user Hermes reads and writes.

    Mirrors the provider's own reads. Per-chat providers read each peer's own
    view. Older ones read the AI peer's view of the user unless observation
    turns that off, when they also fall back to the user's own view.
    """

    user = _clean(getattr(config, "peer_name", None))
    if _provider_maps_per_chat(config) or not getattr(config, "ai_observe_others", True):
        return user, user
    return _clean(getattr(config, "ai_peer", None)), user


def _setting(value: Any) -> str | int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    cleaned = str(value).strip()
    return cleaned[:64] or None


def _provider_version(module: Any) -> str | None:
    """The provider's manifest version. The manifest holds no credentials."""

    try:
        manifest = Path(module.__file__).with_name("plugin.yaml")
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if line.startswith("version:"):
                value = line.split(":", 1)[1].strip().strip("\"'")
                return value if re.fullmatch(r"[0-9A-Za-z.+-]{1,32}", value) else None
    except Exception:
        return None
    return None


def _provider_settings(config: Any) -> dict[str, Any]:
    """Session mapping and recall settings in the provider's own terms.

    Settings a provider does not have are None, so the UI hides them rather
    than showing defaults the provider never applies.
    """

    per_chat = _provider_maps_per_chat(config)
    observer, observed = _memory_relationship(config)
    auto_recall = getattr(config, "auto_recall", None)
    cadence = getattr(config, "dialectic_cadence", None)
    save_messages = getattr(config, "save_messages", None)
    return {
        "session_mapping": "per-chat" if per_chat else "strategy",
        "session_strategy": None if per_chat else _setting(getattr(config, "session_strategy", None)),
        "recall_mode": None if per_chat else _setting(getattr(config, "recall_mode", None)),
        "write_frequency": None if per_chat else _setting(getattr(config, "write_frequency", None)),
        "save_messages": None if per_chat or save_messages is None else bool(save_messages),
        "auto_recall": bool(auto_recall) if isinstance(auto_recall, bool) else None,
        "recall_level": _setting(getattr(config, "dialectic_reasoning_level", None)) if per_chat else None,
        "recall_cadence": cadence if per_chat and type(cadence) is int and cadence > 0 else None,
        "memory_observer": observer,
        "memory_observed": observed,
        "memory_view": "self" if observer and observer == observed else "agent",
    }


def _load_hermes_session_metadata(session_id: str | None) -> dict[str, str]:
    """Read the active profile's session row without crossing profile scope."""

    if not session_id:
        return {}
    db = None
    try:
        # SessionDB resolves the worker's home at call time. Unlike the
        # dashboard's bootstrap helper, read_only never creates/heals a DB.
        from hermes_state import SessionDB

        db = SessionDB(read_only=True)
        resolved_id = db.resolve_session_id(session_id) or session_id
        row = db.get_session(resolved_id) or db.get_session(session_id) or {}
        return {
            key: str(row[key]).strip()
            for key in ("cwd", "title", "title_source")
            if row.get(key) is not None and str(row[key]).strip()
        }
    except Exception:
        # Desktop-provided identifiers remain a valid fallback on older Hermes
        # versions or while the state DB is still bootstrapping.
        return {}
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass


def _positive_int(value: Any) -> int | None:
    return value if type(value) is int and value > 0 else None


# Honcho's default PAGINATION_COUNT_LIMIT. From 3.6.0 a list total past it is
# a lower bound (the limit plus one), and from 3.8.0 every page says how to
# read its total in `total_kind`.
DEFAULT_COUNT_LIMIT = 100_000
TOTAL_KINDS = ("exact", "estimate", "at_least", "at_most")


def _total_kind(total: Any, declared: Any) -> str:
    if declared in TOTAL_KINDS:
        return str(declared)
    # Servers before 3.8 send no kind. Past the default limit the total may be
    # capped, and a lower bound is true on every server.
    return "at_least" if type(total) is int and total > DEFAULT_COUNT_LIMIT else "exact"


def _page_total(page: Any, fallback: int = 0) -> tuple[int, str]:
    """A page's total and how to read it: an SDK page or raw list JSON."""

    if isinstance(page, dict):
        total, declared = page.get("total"), page.get("total_kind")
    else:
        total = getattr(page, "total", None)
        declared = getattr(page, "total_kind", None)  # honcho-ai 2.11+
        if declared not in TOTAL_KINDS:
            # Older SDK pages keep the raw response, so the server's kind survives.
            data = getattr(page, "_data", None)
            declared = data.get("total_kind") if isinstance(data, dict) else None
    if type(total) is not int or total < 0:
        total = fallback
    return total, _total_kind(total, declared)


def _base_snapshot(request: SnapshotRequest, config: Any, provider_version: str | None = None) -> dict[str, Any]:
    configured = bool(getattr(config, "api_key", None) or getattr(config, "base_url", None))
    return {
        "ok": False,
        "state": "checking",
        "version": PLUGIN_VERSION,
        "checked_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "latency_ms": 0,
        "profile": _clean(request.profile) or "default",
        "connection_id": _clean(request.connection_id),
        "config": {
            "enabled": bool(getattr(config, "enabled", False)),
            "configured": configured,
            "host": getattr(config, "host", None),
            "workspace_id": getattr(config, "workspace_id", None),
            "endpoint": _safe_endpoint(getattr(config, "base_url", None), getattr(config, "environment", "production")),
            "provider_version": provider_version,
            **_provider_settings(config),
            "user_peer": getattr(config, "peer_name", None),
            "ai_peer": getattr(config, "ai_peer", None),
            # Hermes's cap on the context it requests. None means Hermes sends
            # no cap and Honcho uses its own server default. Per-chat providers
            # request no session context at all.
            "context_tokens": _positive_int(getattr(config, "context_tokens", None)),
        },
        "totals": {"sessions": None, "peers": None, "conclusions": None},
        "total_kinds": {"sessions": None, "peers": None, "conclusions": None},
        "queue": None,
        "chat": {
            "hermes_session_id": _clean(request.stored_session_id)
            or _clean(request.runtime_session_id),
            "cwd": _clean(request.cwd),
            "honcho_session_id": None,
            "mapping_source": None,
            "found": None,
            "messages": None,
            "messages_kind": None,
            "peers": [],
            "latest_message_at": None,
            "latest_peer_id": None,
            "queue": None,
        },
        "errors": [],
    }


def _operation_base(request: SnapshotRequest) -> dict[str, Any]:
    return {
        "ok": False,
        "state": "checking",
        "checked_at": dt.datetime.now(dt.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z"),
        "profile": _clean(request.profile) or "default",
        "connection_id": _clean(request.connection_id),
        "workspace_id": None,
        "session_id": None,
        "mapping_source": None,
        "found": None,
        "errors": [],
    }


def _is_route_mismatch(request: SnapshotRequest) -> bool:
    active_profile = _clean(request.profile)
    focused_profile = _clean(request.focused_profile)
    active_connection = _clean(request.connection_id)
    focused_connection = _clean(request.focused_connection_id)
    return bool(
        (active_profile and focused_profile and active_profile != focused_profile)
        or (
            active_connection
            and focused_connection
            and active_connection != focused_connection
        )
    )


def _raw_list_page(
    client: Any, path: str, filters: dict[str, Any] | None, *, size: int = 1
) -> dict[str, Any]:
    """Read one page of a Honcho list endpoint as JSON, without SDK models.

    honcho-ai 2.5.1 and older forbid unknown keys inside configuration
    sections. Honcho 3.3 stores `custom_instructions` in `summary`, `dream`
    and `peer_card`, so those SDKs raise ValidationError on a healthy
    workspace or session list. List endpoints never create resources, so this
    keeps the same read-only guarantee. It uses the client's own transport and
    credentials, as the OpenAPI version probe does.
    """

    post = getattr(getattr(client, "_http", None), "post", None)
    if not callable(post):
        raise RuntimeError("Installed honcho-ai has no transport for a model-free list read.")
    page = post(path, body={"filters": filters} if filters else None, query={"page": 1, "size": size})
    if not isinstance(page, dict) or not isinstance(page.get("items"), list):
        raise RuntimeError("Honcho returned a malformed list response.")
    return page


WORKSPACES_LIST_PATH = "/v3/workspaces/list"


def _sessions_list_path(client: Any) -> str:
    workspace_id = _clean(getattr(client, "workspace_id", None))
    if not workspace_id:
        raise RuntimeError("The Honcho client has no workspace.")
    return f"/v3/workspaces/{quote(workspace_id, safe='')}/sessions/list"


def _session_handle(client: Any, session_id: str) -> Any:
    """Build the SDK's Session object for a verified ID without a request.

    `Honcho.session()` is get-or-create, so it is never used for reads. This is
    the constructor the SDK's own list transform calls, taken from the SDK that
    built this client.
    """

    package = type(client).__module__.rpartition(".")[0]
    session_class = getattr(importlib.import_module(f"{package}.session"), "Session", None) if package else None
    if session_class is None:
        raise RuntimeError("Installed honcho-ai has no Session type for a verified session.")
    return session_class(session_id, client)


def _sessions_total(client: Any) -> tuple[int, str]:
    try:
        return _page_total(client.sessions(page=1, size=1))
    except ValidationError:
        return _page_total(_raw_list_page(client, _sessions_list_path(client), None))


def _existing_session(client: Any, session_id: str) -> Any | None:
    """Never trust server-side filtering as proof of an exact session match."""
    try:
        page = client.sessions(filters={"id": session_id}, page=1, size=1)
    except ValidationError:
        items = _raw_list_page(client, _sessions_list_path(client), {"id": session_id})["items"]
        if not items:
            return None
        if len(items) != 1 or not isinstance(items[0], dict) or items[0].get("id") != session_id:
            raise RuntimeError("Honcho returned a session that did not match the requested ID.")
        return _session_handle(client, session_id)
    items = getattr(page, "items", None)
    if not isinstance(items, list):
        raise RuntimeError("Honcho returned a malformed session list response.")
    if not items:
        return None
    if len(items) != 1 or getattr(items[0], "id", None) != session_id:
        raise RuntimeError("Honcho returned a session that did not match the requested ID.")
    return items[0]


def _resolve_focused_session(
    request: SnapshotRequest,
    *,
    config: Any,
    client: Any,
    session_metadata_loader: Callable[[str | None], dict[str, str]] | None,
    result: dict[str, Any],
) -> Any | None:
    session_id = _clean(request.stored_session_id) or _clean(request.runtime_session_id)
    metadata_loader = session_metadata_loader or _load_hermes_session_metadata
    session_metadata = metadata_loader(session_id)
    cwd = _clean(session_metadata.get("cwd")) or _clean(request.cwd)
    title = _clean(session_metadata.get("title")) or _clean(request.session_title)
    title_source = _clean(session_metadata.get("title_source")) or _clean(
        request.session_title_source
    )
    gateway_key = _clean(request.gateway_session_key)
    honcho_session_id = _resolve_session_name(
        config,
        cwd=cwd,
        title=title,
        title_source=title_source,
        session_id=session_id,
        gateway_key=gateway_key,
    )
    result["session_id"] = honcho_session_id
    result["mapping_source"] = _mapping_source(
        config,
        cwd=cwd,
        title=title,
        title_source=title_source,
        session_id=session_id,
        gateway_key=gateway_key,
    )
    if not honcho_session_id:
        result["state"] = "session_unresolved"
        result["errors"].append(
            {"scope": "session", "message": "The focused chat has no resolvable Honcho session."}
        )
        return None

    current_session = _existing_session(client, honcho_session_id)
    result["found"] = current_session is not None
    if current_session is None:
        result["state"] = "session_missing"
        return None
    return current_session


def _honcho_client_module() -> Any:
    """Resolve Honcho inside the request's profile, including catalog installs."""
    from plugins import memory

    resolver = getattr(memory, "import_provider_module", None)
    if resolver is not None:
        # Let Hermes own provider precedence and its per-source module namespace.
        # A resolution failure must not fall back to another profile's provider.
        return resolver("honcho", "client")
    # Compatibility with Hermes releases that only shipped bundled providers.
    return importlib.import_module("plugins.memory.honcho.client")


def _prepare_read(
    request: SnapshotRequest,
    *,
    config_factory: Callable[[], Any] | None,
    client_factory: Callable[[Any], Any] | None,
    session_metadata_loader: Callable[[str | None], dict[str, str]] | None,
) -> tuple[dict[str, Any], Any | None, Any | None, Any | None]:
    result = _operation_base(request)
    if config_factory is None or client_factory is None:
        honcho = _honcho_client_module()
        config_factory = config_factory or cast(Callable[[], Any], honcho.HonchoClientConfig.from_global_config)
        client_factory = client_factory or cast(Callable[[Any], Any], honcho.get_honcho_client)

    config = config_factory()
    result["workspace_id"] = getattr(config, "workspace_id", None)
    if _is_route_mismatch(request):
        result["state"] = "route_mismatch"
        result["errors"].append(
            {
                "scope": "routing",
                "message": "Focused chat belongs to a different Hermes profile or connection; Honcho reads were blocked.",
            }
        )
        return result, config, None, None
    if not bool(getattr(config, "api_key", None) or getattr(config, "base_url", None)):
        result["state"] = "not_configured"
        result["errors"].append(
            {"scope": "configuration", "message": "Honcho is not configured for this Hermes profile."}
        )
        return result, config, None, None
    if not bool(getattr(config, "enabled", False)):
        result["state"] = "disabled"
        result["errors"].append(
            {"scope": "configuration", "message": "Honcho is configured but disabled for this Hermes profile."}
        )
        return result, config, None, None

    try:
        client = client_factory(config)
        if not _verify_existing_workspace(client, config.workspace_id):
            result["state"] = "workspace_missing"
            result["errors"].append(
                {
                    "scope": "workspace",
                    "message": "The configured Honcho workspace does not exist; read-only mode will not create it.",
                }
            )
            return result, config, client, None
        current_session = _resolve_focused_session(
            request,
            config=config,
            client=client,
            session_metadata_loader=session_metadata_loader,
            result=result,
        )
    except Exception as exc:
        result["state"] = "unreachable"
        result["errors"].append({"scope": "session", "message": _safe_error(exc)})
        return result, config, locals().get("client"), None

    if current_session is not None:
        result["ok"] = True
        result["state"] = "connected"
    return result, config, client, current_session


def _message_payload(message: Any) -> dict[str, Any]:
    required = ("id", "content", "peer_id", "session_id", "created_at")
    if any(not hasattr(message, field) for field in required):
        raise ValueError("Honcho returned a malformed message item.")
    raw_content = str(message.content or "")
    return {
        "id": str(message.id),
        "content": raw_content[:MAX_MESSAGE_CONTENT_CHARS],
        "content_truncated": len(raw_content) > MAX_MESSAGE_CONTENT_CHARS,
        "peer_id": str(message.peer_id),
        "session_id": str(message.session_id),
        "created_at": _iso(message.created_at),
        "token_count": getattr(message, "token_count", None),
        "metadata": _safe_json(getattr(message, "metadata", {}) or {}),
    }


def _is_supported_upload_type(content_type: str) -> bool:
    return content_type in SUPPORTED_UPLOAD_TYPES or content_type.startswith("text/")


def _collect_upload_ticket(
    request: UploadTicketRequest,
    *,
    config_factory: Callable[[], Any] | None = None,
    client_factory: Callable[[Any], Any] | None = None,
    session_metadata_loader: Callable[[str | None], dict[str, str]] | None = None,
    ticket_store: Callable[[dict[str, Any]], str] | None = None,
) -> dict[str, Any]:
    result, config, _client, current_session = _prepare_read(
        request,
        config_factory=config_factory,
        client_factory=client_factory,
        session_metadata_loader=session_metadata_loader,
    )
    result.update(
        {
            "ticket": None,
            "expires_at": None,
            "target": {
                "workspace_id": result.get("workspace_id"),
                "session_id": result.get("session_id"),
                "peer_id": getattr(config, "peer_name", None),
            },
            "file": {
                "filename": request.filename,
                "content_type": request.content_type,
                "size": request.size,
                "source_kind": request.source_kind,
            },
            "capabilities": {
                "upload_file": False,
                "exact_message_readback": False,
                "honcho_default_max_file_size": HONCHO_DEFAULT_MAX_FILE_SIZE,
                "server_max_file_size": None,
            },
        }
    )
    if current_session is None:
        return result
    if not _is_supported_upload_type(request.content_type):
        result["ok"] = False
        result["state"] = "unsupported_file_type"
        result["errors"].append(
            {
                "scope": "upload.file",
                "message": "Honcho file ingestion supports PDF, JSON, and text content.",
            }
        )
        return result
    upload_file = getattr(current_session, "upload_file", None)
    get_message = getattr(current_session, "get_message", None)
    result["capabilities"]["upload_file"] = callable(upload_file)
    result["capabilities"]["exact_message_readback"] = callable(get_message)
    if not callable(upload_file) or not callable(get_message):
        result["ok"] = False
        result["state"] = "unsupported_sdk"
        result["errors"].append(
            {
                "scope": "upload.sdk",
                "message": "The installed honcho-ai SDK does not expose upload with exact message readback.",
            }
        )
        return result

    peer_id = _clean(getattr(config, "peer_name", None))
    peers = current_session.peers()
    peer_ids = {
        str(peer if isinstance(peer, str) else getattr(peer, "id", ""))
        for peer in peers
    }
    if not peer_id or peer_id not in peer_ids:
        result["ok"] = False
        result["state"] = "peer_unavailable"
        result["errors"].append(
            {
                "scope": "upload.peer",
                "message": "The configured user peer is not attached to the focused Honcho session.",
            }
        )
        return result
    ticket_store = ticket_store or _store_upload_ticket

    expires_at = time.time() + UPLOAD_TICKET_TTL_SECONDS
    ticket_payload = {
        "request": request.model_dump(),
        "workspace_id": result["workspace_id"],
        "session_id": result["session_id"],
        "peer_id": peer_id,
        "filename": request.filename,
        "content_type": request.content_type,
        "size": request.size,
        "source_kind": request.source_kind,
        "expires_at": expires_at,
    }
    result["ticket"] = ticket_store(ticket_payload)
    result["expires_at"] = dt.datetime.fromtimestamp(
        expires_at, tz=dt.timezone.utc
    ).isoformat().replace("+00:00", "Z")
    result["ok"] = True
    result["state"] = "ready"
    return result


def _collect_upload(
    ticket: dict[str, Any],
    *,
    filename: str,
    content_type: str,
    content: bytes,
    config_factory: Callable[[], Any] | None = None,
    client_factory: Callable[[Any], Any] | None = None,
    session_metadata_loader: Callable[[str | None], dict[str, str]] | None = None,
) -> dict[str, Any]:
    request = UploadTicketRequest.model_validate(ticket["request"])
    result, config, _client, current_session = _prepare_read(
        request,
        config_factory=config_factory,
        client_factory=client_factory,
        session_metadata_loader=session_metadata_loader,
    )
    result.update(
        {
            "committed": False,
            "created_count": 0,
            "created": [],
            "file": {
                "filename": filename,
                "content_type": content_type,
                "size": len(content),
                "source_kind": ticket.get("source_kind"),
            },
            "verified_count": 0,
            "target": {
                "workspace_id": ticket.get("workspace_id"),
                "session_id": ticket.get("session_id"),
                "peer_id": ticket.get("peer_id"),
            },
        }
    )
    if current_session is None:
        return result

    expected = (
        ticket.get("workspace_id"),
        ticket.get("session_id"),
        ticket.get("peer_id"),
        ticket.get("filename"),
        ticket.get("content_type"),
        ticket.get("size"),
    )
    actual = (
        result.get("workspace_id"),
        result.get("session_id"),
        _clean(getattr(config, "peer_name", None)),
        filename,
        content_type,
        len(content),
    )
    if expected != actual:
        result["ok"] = False
        result["state"] = "ticket_mismatch"
        result["errors"].append(
            {"scope": "upload.ticket", "message": "The selected file no longer matches the confirmed upload target."}
        )
        return result

    peer_id = str(ticket["peer_id"])
    peer_ids = {
        str(peer if isinstance(peer, str) else getattr(peer, "id", ""))
        for peer in current_session.peers()
    }
    if peer_id not in peer_ids:
        result["ok"] = False
        result["state"] = "peer_unavailable"
        result["errors"].append(
            {"scope": "upload.peer", "message": "The confirmed user peer is no longer attached to this session."}
        )
        return result

    try:
        # A lost response is not evidence of a failed non-idempotent write.
        result["committed"] = None
        uploaded = current_session.upload_file(
            file=(filename, content, content_type),
            peer=peer_id,
            metadata={
                "source": "hermes-desktop",
                "source_kind": str(ticket.get("source_kind") or "file"),
            },
        )
        if not isinstance(uploaded, list) or not uploaded:
            raise RuntimeError("Honcho returned no created messages for the upload.")
        result["committed"] = True
        result["created_count"] = len(uploaded)

        for created in uploaded:
            message_id = str(getattr(created, "id", ""))
            if not message_id:
                raise RuntimeError("Honcho returned a created message without an ID.")
            readback = current_session.get_message(message_id)
            if (
                str(getattr(readback, "id", "")) != message_id
                or str(getattr(readback, "session_id", "")) != str(ticket["session_id"])
                or str(getattr(readback, "peer_id", "")) != peer_id
            ):
                raise RuntimeError("Created message readback did not match the confirmed session and peer.")
            result["created"].append(_message_payload(readback))
            result["verified_count"] = len(result["created"])
        result.update(
            {
                "ok": True,
                "state": "verified",
            }
        )
    except Exception as exc:
        result["ok"] = False
        result["state"] = "verification_failed" if result["committed"] else "outcome_unknown"
        result["errors"].append({
            "scope": "upload",
            "message": f"{_safe_error(exc)} Check this session's Messages before retrying.",
        })
    return result


def _collect_messages(
    request: MessagesRequest,
    *,
    config_factory: Callable[[], Any] | None = None,
    client_factory: Callable[[Any], Any] | None = None,
    session_metadata_loader: Callable[[str | None], dict[str, str]] | None = None,
) -> dict[str, Any]:
    result, _config, _client, current_session = _prepare_read(
        request,
        config_factory=config_factory,
        client_factory=client_factory,
        session_metadata_loader=session_metadata_loader,
    )
    result.update(
        {"page": request.page, "size": request.size, "pages": 0, "total": 0, "total_kind": "exact", "items": []}
    )
    if current_session is None:
        return result

    try:
        page = current_session.messages(
            page=request.page, size=request.size, reverse=True
        )
        items = getattr(page, "items", None)
        if not isinstance(items, list):
            raise RuntimeError("Honcho returned a malformed message page.")
        safe_items = []
        for item in items[: request.size]:
            try:
                safe_items.append(_message_payload(item))
            except Exception as exc:
                result["errors"].append(
                    {"scope": "messages.item", "message": _safe_error(exc)}
                )
        total, total_kind = _page_total(page, len(safe_items))
        result.update(
            {
                "page": int(getattr(page, "page", request.page) or request.page),
                "size": int(getattr(page, "size", request.size) or request.size),
                "pages": int(getattr(page, "pages", 0) or 0),
                "total": total,
                "total_kind": total_kind,
                "items": safe_items,
            }
        )
    except Exception as exc:
        result["ok"] = False
        result["state"] = "unavailable"
        result["errors"].append({"scope": "messages", "message": _safe_error(exc)})
    return result


def _collect_activity(
    request: ActivityRequest,
    *,
    config_factory: Callable[[], Any] | None = None,
    client_factory: Callable[[Any], Any] | None = None,
    session_metadata_loader: Callable[[str | None], dict[str, str]] | None = None,
) -> dict[str, Any]:
    result, _config, client, current_session = _prepare_read(
        request,
        config_factory=config_factory,
        client_factory=client_factory,
        session_metadata_loader=session_metadata_loader,
    )
    try:
        sdk_version = importlib.metadata.version("honcho-ai")
    except importlib.metadata.PackageNotFoundError:
        sdk_version = None
    result.update(
        {
            "sdk_version": sdk_version,
            "workspace_queue": None,
            "session_queue": None,
            "failed": None,
            "recent_tasks": [],
            "stale_at": result["checked_at"],
            "capabilities": {
                "aggregate_queue": False,
                "failed_task_detail": False,
                "recent_task_detail": False,
            },
            "capability_note": (
                "The installed Honcho queue API exposes aggregate totals only; "
                "failed counts and recent task or error records are unavailable."
            ),
        }
    )
    if current_session is None:
        return result

    successful_reads = 0
    try:
        queue_status = getattr(client, "queue_status", None)
        if not callable(queue_status):
            raise RuntimeError("Installed honcho-ai does not expose workspace queue status.")
        status = queue_status()
        result["workspace_queue"] = _queue_payload(status)
        result["capabilities"]["aggregate_queue"] = True
        if hasattr(status, "failed_work_units"):
            result["failed"] = int(getattr(status, "failed_work_units", 0) or 0)
            result["capabilities"]["failed_task_detail"] = True
        successful_reads += 1
    except Exception as exc:
        result["errors"].append(
            {"scope": "activity.workspace", "message": _safe_error(exc)}
        )

    try:
        queue_status = getattr(current_session, "queue_status", None)
        if not callable(queue_status):
            raise RuntimeError("Installed honcho-ai does not expose session queue status.")
        result["session_queue"] = _queue_payload(queue_status())
        successful_reads += 1
    except Exception as exc:
        result["errors"].append(
            {"scope": "activity.session", "message": _safe_error(exc)}
        )

    if successful_reads:
        result["ok"] = True
        result["state"] = "partial" if result["errors"] else "connected"
    else:
        result["ok"] = False
        result["state"] = "unavailable"
    return result


def _existing_scope(client: Any, scope_id: str) -> bool:
    """Never provision recall boundaries or treat a partial list as absence."""
    get_scope = getattr(client, "get_scope", None)
    if callable(get_scope):
        try:
            scope = get_scope(scope_id)
        except Exception as exc:
            if getattr(exc, "status", None) == 404:
                return False
            raise
        if str(getattr(scope, "id", "")) != scope_id:
            raise RuntimeError("Honcho returned a mismatched scope.")
        return True

    # SDK 2.4 has only the non-creating list API. Bound work on large fleets,
    # reporting an incomplete lookup instead of falsely claiming absence.
    for page_number in range(1, 101):
        page = client.scopes(page=page_number, size=100)
        items = getattr(page, "items", None)
        if not isinstance(items, list):
            raise RuntimeError("Honcho returned a malformed scope page.")
        if any(str(getattr(item, "id", "")) == scope_id for item in items):
            return True
        if page_number >= int(getattr(page, "pages", 0) or 0):
            return False
    raise RuntimeError("Scope lookup exceeded its page budget; existence is unknown.")


def _collect_search(
    request: SearchRequest,
    *,
    config_factory: Callable[[], Any] | None = None,
    client_factory: Callable[[Any], Any] | None = None,
    session_metadata_loader: Callable[[str | None], dict[str, str]] | None = None,
) -> dict[str, Any]:
    result, config, client, current_session = _prepare_read(
        request,
        config_factory=config_factory,
        client_factory=_search_client_factory(client_factory),
        session_metadata_loader=session_metadata_loader,
    )
    result.update(
        {
            "scope": request.scope,
            "scope_id": request.scope_id,
            "query": request.query,
            "limit": request.limit,
            "target_peer_id": getattr(config, "peer_name", None),
            "ordering": "honcho_relevance",
            "items": [],
        }
    )
    if current_session is None:
        return result

    try:
        operation_kwargs: dict[str, Any] = {}
        if request.scope == "session":
            operation = getattr(current_session, "search", None)
        elif request.scope == "peer":
            peer_id = _clean(getattr(config, "peer_name", None))
            list_peers = getattr(current_session, "peers", None)
            if not peer_id or not callable(list_peers):
                result["ok"] = False
                result["state"] = "peer_unavailable"
                result["errors"].append(
                    {
                        "scope": "search",
                        "message": "The configured user peer could not be resolved safely.",
                    }
                )
                return result
            peers = list_peers()
            if not isinstance(peers, list):
                raise RuntimeError("Honcho returned a malformed session peer response.")
            peer = next(
                (item for item in peers if str(getattr(item, "id", "")) == peer_id),
                None,
            )
            if peer is None:
                result["ok"] = False
                result["state"] = "peer_unavailable"
                result["errors"].append(
                    {
                        "scope": "search",
                        "message": "The configured user peer is not attached to this Honcho session.",
                    }
                )
                return result
            operation = getattr(peer, "search", None)
        elif request.scope == "workspace":
            operation = getattr(client, "search", None)
        else:
            scope_id = _clean(request.scope_id)
            list_scopes = getattr(client, "scopes", None)
            operation = getattr(client, "search", None)
            if not scope_id:
                result["ok"] = False
                result["state"] = "invalid_scope"
                result["errors"].append(
                    {"scope": "search.scope", "message": "Select an existing Honcho scope."}
                )
                return result
            if not callable(list_scopes) or not callable(operation) or not _supports_parameter(
                operation, "scope"
            ):
                result["ok"] = False
                result["state"] = "unsupported_sdk"
                result["errors"].append(
                    {
                        "scope": "search.scope",
                        "message": "The installed honcho-ai SDK does not expose scope-qualified search.",
                    }
                )
                return result
            if not _existing_scope(client, scope_id):
                result["ok"] = False
                result["state"] = "scope_missing"
                result["errors"].append(
                    {"scope": "search.scope", "message": "The selected Honcho scope does not exist."}
                )
                return result
            operation_kwargs["scope"] = scope_id

        if not callable(operation) or any(
            not _supports_parameter(operation, name) for name in ("query", "limit")
        ):
            raise RuntimeError(
                f"Installed honcho-ai does not support {request.scope} search."
            )
        items = operation(query=request.query, limit=request.limit, **operation_kwargs)
        if not isinstance(items, list):
            raise RuntimeError("Honcho returned a malformed search response.")
        safe_items = []
        for rank, item in enumerate(items[: request.limit], start=1):
            try:
                payload = _message_payload(item)
                payload.update({"rank": rank, "relevance_score": None})
                safe_items.append(payload)
            except Exception as exc:
                result["errors"].append(
                    {"scope": "search.item", "message": _safe_error(exc)}
                )
        result["items"] = safe_items
        result["ok"] = True
        result["state"] = "partial" if result["errors"] else "connected"
    except Exception as exc:
        result["ok"] = False
        result["state"] = "unavailable"
        result["errors"].append({"scope": "search", "message": _search_error_message(exc)})
    return result


def _collect_scopes(
    request: ScopesRequest,
    *,
    config_factory: Callable[[], Any] | None = None,
    client_factory: Callable[[Any], Any] | None = None,
    session_metadata_loader: Callable[[str | None], dict[str, str]] | None = None,
) -> dict[str, Any]:
    result, _config, client, current_session = _prepare_read(
        request,
        config_factory=config_factory,
        client_factory=client_factory,
        session_metadata_loader=session_metadata_loader,
    )
    result.update(
        {
            "page": request.page,
            "size": request.size,
            "pages": 0,
            "total": 0,
            "items": [],
            "capabilities": {"scope_listing": False, "scope_search": False},
        }
    )
    if current_session is None:
        return result

    try:
        operation = getattr(client, "scopes", None)
        search = getattr(client, "search", None)
        if not callable(operation) or any(
            not _supports_parameter(operation, name) for name in ("page", "size")
        ):
            result["ok"] = False
            result["state"] = "unsupported_sdk"
            result["errors"].append(
                {
                    "scope": "scopes.sdk",
                    "message": "The installed honcho-ai SDK does not expose read-only scope listing.",
                }
            )
            return result
        page = operation(page=request.page, size=request.size)
        items = getattr(page, "items", None)
        if not isinstance(items, list):
            raise RuntimeError("Honcho returned a malformed scope page.")
        result["capabilities"]["scope_listing"] = True
        result["capabilities"]["scope_search"] = bool(
            callable(search) and _supports_parameter(search, "scope")
        )
        safe_items = []
        for item in items[: request.size]:
            if not hasattr(item, "id"):
                result["errors"].append(
                    {"scope": "scopes.item", "message": "Honcho returned a malformed scope item."}
                )
                continue
            safe_items.append(
                {
                    "id": str(item.id),
                    "workspace_id": str(getattr(item, "workspace_id", result["workspace_id"])),
                    "created_at": _iso(getattr(item, "created_at", None)),
                    "metadata": _safe_json(getattr(item, "metadata", None) or {}),
                }
            )
        result.update(
            {
                "page": int(getattr(page, "page", request.page) or request.page),
                "size": int(getattr(page, "size", request.size) or request.size),
                "pages": int(getattr(page, "pages", 0) or 0),
                "total": int(getattr(page, "total", len(safe_items)) or 0),
                "items": safe_items,
                "ok": True,
                "state": "partial" if result["errors"] else "connected",
            }
        )
    except Exception as exc:
        result["ok"] = False
        result["state"] = "unavailable"
        result["errors"].append({"scope": "scopes", "message": _safe_error(exc)})
    return result


def _collect_context(
    request: ContextRequest,
    *,
    config_factory: Callable[[], Any] | None = None,
    client_factory: Callable[[Any], Any] | None = None,
    session_metadata_loader: Callable[[str | None], dict[str, str]] | None = None,
) -> dict[str, Any]:
    result, config, _client, current_session = _prepare_read(
        request,
        config_factory=config_factory,
        client_factory=client_factory,
        session_metadata_loader=session_metadata_loader,
    )
    target_id = _clean(request.target_peer) or _clean(
        getattr(config, "peer_name", None)
    )
    relationship_observer, relationship_observed = (
        _memory_relationship(config) if config is not None else (None, None)
    )
    # The provider's own view: the AI peer's view of the user, or each peer's
    # own view when nobody observes anyone else.
    self_view = bool(relationship_observer) and relationship_observer == relationship_observed
    observer_id = target_id if self_view else _clean(getattr(config, "ai_peer", None))
    result.update(
        {
            "target_peer_id": target_id,
            "observer_peer_id": observer_id,
            "token_budget": request.token_budget,
            "session": None,
            "peer_context": None,
            "session_representation": None,
            # Both stored summaries, independent of the token budget. None
            # until the read succeeds, so absent is not reported as empty.
            "stored_summaries": None,
            "peer_card": [],
            "layers": {
                "peer_card": False,
                "conclusions": False,
                "summaries": False,
                "messages": False,
            },
            "capabilities": {"native_session_scope": False},
            "preview": None,
            "copy_text": "",
            "character_count": 0,
            "token_estimate": 0,
            "scope_explanation": (
                "Session context is limited to the resolved Honcho session. "
                "Peer context and the peer card are workspace-wide memory for the target peer."
            ),
        }
    )
    if current_session is None:
        return result
    if not target_id or not observer_id:
        result["ok"] = False
        result["state"] = "peer_unavailable"
        result["errors"].append(
            {
                "scope": "context",
                "message": "The context target or observer peer is not configured.",
            }
        )
        return result

    try:
        list_peers = getattr(current_session, "peers", None)
        if not callable(list_peers):
            raise RuntimeError("Installed honcho-ai does not expose session peers.")
        peers = list_peers()
        if not isinstance(peers, list):
            raise RuntimeError("Honcho returned a malformed session peer response.")
        by_id = {str(getattr(peer, "id", "")): peer for peer in peers}
    except Exception as exc:
        result["ok"] = False
        result["state"] = "unavailable"
        result["errors"].append({"scope": "context.peers", "message": _safe_error(exc)})
        return result

    target = by_id.get(target_id)
    observer = by_id.get(observer_id)
    if target is None or observer is None:
        result["ok"] = False
        result["state"] = "peer_unavailable"
        result["errors"].append(
            {
                "scope": "context",
                "message": "The selected target or observer is not attached to this Honcho session.",
            }
        )
        return result

    successful_reads = 0
    session_context = None
    try:
        context_operation = getattr(current_session, "context", None)
        required = ("summary", "tokens", "peer_target", "peer_perspective")
        if not callable(context_operation) or any(
            not _supports_parameter(context_operation, name) for name in required
        ):
            raise RuntimeError(
                "Installed honcho-ai does not support bounded focused-session context."
            )
        context_kwargs = {
            "summary": True,
            "tokens": request.token_budget,
            "peer_target": target_id,
        }
        # Without a perspective Honcho returns the target's own view, which is
        # the same reading as perspective == target.
        if observer_id != target_id:
            context_kwargs["peer_perspective"] = observer_id
        if _supports_parameter(context_operation, "limit_to_session"):
            context_kwargs["limit_to_session"] = True
            result["capabilities"]["native_session_scope"] = True
            result["scope_explanation"] = (
                "Session context uses Honcho's native session boundary for the resolved "
                "session. Peer context and the peer card remain workspace-wide memory "
                "for the target peer."
            )
        session_context = context_operation(**context_kwargs)
        raw_messages = getattr(session_context, "messages", []) or []
        if not isinstance(raw_messages, list):
            raise RuntimeError("Honcho returned malformed context messages.")
        messages = []
        for item in raw_messages[:100]:
            try:
                messages.append(_message_payload(item))
            except Exception as exc:
                result["errors"].append(
                    {"scope": "context.message", "message": _safe_error(exc)}
                )
        raw_summary = getattr(session_context, "summary", None)
        summary = str(getattr(raw_summary, "content", raw_summary) or "")
        representation = str(
            getattr(session_context, "peer_representation", None)
            or getattr(session_context, "representation", "") or ""
        )
        result["session"] = {
            "summary": summary[:MAX_MESSAGE_CONTENT_CHARS],
            "summary_truncated": len(summary) > MAX_MESSAGE_CONTENT_CHARS,
            "representation": representation[:MAX_MESSAGE_CONTENT_CHARS],
            "representation_truncated": len(representation)
            > MAX_MESSAGE_CONTENT_CHARS,
            "messages": messages,
            # SessionContext does not expose a total token count in SDK 2.x.
            # The summary count alone is not a total for all context layers.
            "token_count": getattr(session_context, "token_count", None),
        }
        result["layers"]["summaries"] = bool(summary)
        result["layers"]["conclusions"] = bool(representation)
        result["layers"]["messages"] = bool(messages)
        successful_reads += 1
    except Exception as exc:
        result["errors"].append(
            {"scope": "context.session", "message": _safe_error(exc)}
        )

    # Honcho gives the summary at most 40% of the budget left after the
    # representation and peer card, and returns none when it does not fit.
    # Read the stored summaries too, so a small preview budget is never shown
    # as "no summary".
    try:
        summaries_operation = getattr(current_session, "summaries", None)
        if not callable(summaries_operation):
            raise RuntimeError("Installed honcho-ai does not expose stored summaries.")
        stored = summaries_operation()
        result["stored_summaries"] = {
            kind: _summary_payload(getattr(stored, f"{kind}_summary", None))
            for kind in ("short", "long")
        }
        successful_reads += 1
    except Exception as exc:
        result["errors"].append(
            {"scope": "context.summaries", "message": _safe_error(exc)}
        )

    try:
        peer_context_operation = getattr(observer, "context", None)
        if not callable(peer_context_operation) or not _supports_parameter(
            peer_context_operation, "target"
        ):
            raise RuntimeError("Installed honcho-ai does not expose peer context.")
        raw_peer_context = peer_context_operation(target=target_id)
        peer_context = str(
            getattr(raw_peer_context, "representation", raw_peer_context) or ""
        )
        result["peer_context"] = peer_context[:MAX_MESSAGE_CONTENT_CHARS]
        successful_reads += 1
    except Exception as exc:
        result["errors"].append(
            {"scope": "context.peer", "message": _safe_error(exc)}
        )

    try:
        representation_operation = getattr(observer, "representation", None)
        if not callable(representation_operation) or any(
            not _supports_parameter(representation_operation, name)
            for name in ("session", "target")
        ):
            raise RuntimeError("Installed honcho-ai does not expose session representation.")
        representation = str(
            representation_operation(session=result["session_id"], target=target_id)
            or ""
        )
        result["session_representation"] = representation[
            :MAX_MESSAGE_CONTENT_CHARS
        ]
        result["layers"]["conclusions"] = bool(
            representation or result["layers"]["conclusions"]
        )
        successful_reads += 1
    except Exception as exc:
        result["errors"].append(
            {"scope": "context.representation", "message": _safe_error(exc)}
        )

    try:
        card_operation = getattr(target, "get_card", None)
        if not callable(card_operation):
            card_operation = getattr(target, "card", None)
        if not callable(card_operation):
            raise RuntimeError("Installed honcho-ai does not expose peer cards.")
        card = card_operation()
        if card is None:
            card = []
        if not isinstance(card, list):
            raise RuntimeError("Honcho returned a malformed peer card.")
        result["peer_card"] = [str(entry)[:4000] for entry in card[:100]]
        result["layers"]["peer_card"] = bool(result["peer_card"])
        successful_reads += 1
    except Exception as exc:
        result["errors"].append(
            {"scope": "context.peer_card", "message": _safe_error(exc)}
        )

    session_payload = result["session"] or {}
    copy_sections: list[str] = []
    seen_sections: set[str] = set()

    def append_copy_section(label: str, value: Any) -> None:
        content = str(value or "").strip()
        if not content or content in seen_sections:
            return
        seen_sections.add(content)
        copy_sections.append(f"[{label}]\n{content}")

    append_copy_section("SESSION REPRESENTATION", result["session_representation"])
    append_copy_section("SESSION CONTEXT", session_payload.get("representation"))
    append_copy_section("SESSION SUMMARY", session_payload.get("summary"))
    if session_payload.get("messages"):
        append_copy_section(
            "SESSION MESSAGES",
            "\n\n".join(
                f"{message['peer_id']}: {message['content']}"
                for message in session_payload["messages"]
            ),
        )
    append_copy_section("PEER CONTEXT", result["peer_context"])
    if result["peer_card"]:
        append_copy_section("PEER CARD", "\n".join(result["peer_card"]))
    result["copy_text"] = "\n\n".join(copy_sections)
    result["character_count"] = len(result["copy_text"])
    result["token_estimate"] = (
        (result["character_count"] + 3) // 4 if result["character_count"] else 0
    )
    result["preview"] = next(
        (
            value
            for value in (
                result["session_representation"],
                session_payload.get("representation"),
                session_payload.get("summary"),
                result["peer_context"],
            )
            if value
        ),
        None,
    )
    if successful_reads:
        result["ok"] = True
        result["state"] = "partial" if result["errors"] else "connected"
    else:
        result["ok"] = False
        result["state"] = "unavailable"
    return result


def _summary_payload(summary: Any) -> dict[str, Any] | None:
    if summary is None:
        return None
    content = getattr(summary, "content", None)
    if not isinstance(content, str):
        raise ValueError("Honcho returned a malformed summary.")
    token_count = getattr(summary, "token_count", None)
    return {
        "content": content[:MAX_MESSAGE_CONTENT_CHARS],
        "content_truncated": len(content) > MAX_MESSAGE_CONTENT_CHARS,
        "token_count": token_count if type(token_count) is int and token_count >= 0 else None,
        "created_at": _iso(getattr(summary, "created_at", None)),
    }


def _supports_parameter(operation: Callable[..., Any], name: str) -> bool:
    try:
        return name in inspect.signature(operation).parameters
    except (TypeError, ValueError):
        return False


def _conclusion_payload(item: Any, current_session_id: str) -> dict[str, Any]:
    required = (
        "id",
        "content",
        "observer_id",
        "observed_id",
        "created_at",
    )
    if any(not hasattr(item, field) for field in required):
        raise ValueError("Honcho returned a malformed conclusion item.")
    source_session = getattr(item, "session_id", None)
    content = str(item.content or "")
    source_ids = getattr(item, "source_ids", None)
    times_derived = getattr(item, "times_derived", None)
    if source_ids is not None and (
        not isinstance(source_ids, list)
        or any(not isinstance(source, str) for source in source_ids)
    ):
        raise ValueError("Honcho returned malformed conclusion source IDs.")
    if times_derived is not None and (
        type(times_derived) is not int or times_derived < 0
    ):
        raise ValueError("Honcho returned a malformed derivation count.")
    # Honcho 3.5 citations (honcho-ai 2.8+): the messages an explicit
    # conclusion was derived from. None for other levels, for older records,
    # and whenever the SDK or server predates them.
    cited = getattr(item, "source_message_ids", None)
    if cited is not None and (
        not isinstance(cited, list) or any(not isinstance(message_id, str) for message_id in cited)
    ):
        raise ValueError("Honcho returned malformed cited message IDs.")
    return {
        "id": str(item.id),
        "content": content[:MAX_MESSAGE_CONTENT_CHARS],
        "content_truncated": len(content) > MAX_MESSAGE_CONTENT_CHARS,
        "observer_id": str(item.observer_id),
        "observed_id": str(item.observed_id),
        "level": str(getattr(item, "level", "unknown") or "unknown"),
        "source_session_id": str(source_session) if source_session else None,
        # These are parent CONCLUSION IDs, not message IDs (Honcho 3.2).
        "source_ids": source_ids[:100] if source_ids is not None else None,
        "source_ids_truncated": bool(source_ids and len(source_ids) > 100),
        "source_message_ids": cited[:100] if cited is not None else None,
        "source_message_ids_truncated": bool(cited and len(cited) > 100),
        "times_derived": times_derived,
        "created_at": _iso(item.created_at),
        "belongs_to_current_session": source_session == current_session_id,
    }


def _collect_conclusions(
    request: ConclusionsRequest,
    *,
    config_factory: Callable[[], Any] | None = None,
    client_factory: Callable[[Any], Any] | None = None,
    session_metadata_loader: Callable[[str | None], dict[str, str]] | None = None,
) -> dict[str, Any]:
    result, config, _client, current_session = _prepare_read(
        request,
        config_factory=config_factory,
        client_factory=client_factory,
        session_metadata_loader=session_metadata_loader,
    )
    observer_id, observed_id = _memory_relationship(config) if config is not None else (None, None)
    result.update(
        {
            "scope": request.scope,
            "observer_id": observer_id,
            "observed_id": observed_id,
            "page": request.page,
            "size": request.size,
            "pages": 0,
            "total": 0,
            "total_kind": "exact",
            "items": [],
        }
    )
    if current_session is None:
        return result

    if not observer_id or not observed_id:
        result["ok"] = False
        result["state"] = "peer_unavailable"
        result["errors"].append(
            {
                "scope": "conclusions",
                "message": "The configured AI observer and user peer could not be resolved safely.",
            }
        )
        return result

    try:
        list_peers = getattr(current_session, "peers", None)
        if not callable(list_peers):
            raise RuntimeError("Installed honcho-ai does not expose session peers.")
        peers = list_peers()
        if not isinstance(peers, list):
            raise RuntimeError("Honcho returned a malformed session peer response.")
        by_id = {str(getattr(peer, "id", "")): peer for peer in peers}
        observer = by_id.get(observer_id)
        if observer is None or observed_id not in by_id:
            result["ok"] = False
            result["state"] = "peer_unavailable"
            result["errors"].append(
                {
                    "scope": "conclusions",
                    "message": "The configured AI observer or user peer is not attached to this Honcho session.",
                }
            )
            return result

        conclusions_of = getattr(observer, "conclusions_of", None)
        if not callable(conclusions_of):
            raise RuntimeError("Installed honcho-ai does not expose conclusion provenance.")
        list_conclusions = getattr(conclusions_of(observed_id), "list", None)
        if not callable(list_conclusions):
            raise RuntimeError("Installed honcho-ai cannot list conclusions.")
        kwargs: dict[str, Any] = {"page": request.page, "size": request.size}
        if request.scope == "current":
            if not _supports_parameter(list_conclusions, "session"):
                raise RuntimeError(
                    "Installed honcho-ai cannot scope conclusions to the current session."
                )
            kwargs["session"] = result["session_id"]
        # Honcho lists conclusions newest first; `reverse=True` means oldest
        # first (unlike messages, whose default is oldest first). State the
        # default explicitly so an SDK default change cannot flip the order.
        if _supports_parameter(list_conclusions, "reverse"):
            kwargs["reverse"] = False
        page = list_conclusions(**kwargs)
        items = getattr(page, "items", None)
        if not isinstance(items, list):
            raise RuntimeError("Honcho returned a malformed conclusion page.")
        safe_items = []
        for item in items[: request.size]:
            try:
                safe_items.append(_conclusion_payload(item, result["session_id"]))
            except Exception as exc:
                result["errors"].append(
                    {"scope": "conclusions.item", "message": _safe_error(exc)}
                )
        total, total_kind = _page_total(page, len(safe_items))
        result.update(
            {
                "page": int(getattr(page, "page", request.page) or request.page),
                "size": int(getattr(page, "size", request.size) or request.size),
                "pages": int(getattr(page, "pages", 0) or 0),
                "total": total,
                "total_kind": total_kind,
                "items": safe_items,
            }
        )
    except Exception as exc:
        result["ok"] = False
        result["state"] = "unavailable"
        result["errors"].append(
            {"scope": "conclusions", "message": _safe_error(exc)}
        )
    return result


def _isolated_client_factory(factories: dict[str, Any]) -> Callable[[Any], Any]:
    factory = factories.get("client_factory")
    if factory is None:
        factory = _honcho_client_module().get_honcho_client

    def isolated_client(config: Any) -> Any:
        # The Hermes client is cached. Change retry policy on request-local
        # SDK wrappers only, never its shared transport or credentials.
        client = copy.copy(factory(config))
        client._http = copy.copy(client._http)
        client._http.max_retries = 0
        client._http.timeout = 15
        return client

    return isolated_client


SEARCH_TIMEOUT_SECONDS = 15


def _search_client_factory(factory: Callable[[Any], Any] | None) -> Callable[[Any], Any]:
    """A request-local client that never repeats a search.

    Honcho 3.7 bounds message search with DB_SEARCH_STATEMENT_TIMEOUT_MS
    (60 s by default) and answers 504 past it. The SDK retries 5xx and
    timeouts, which would start the same slow search again. The collector
    gives up after REQUEST_TIMEOUT_SECONDS, so the SDK call stops before that
    instead of running on in the worker thread.
    """

    if factory is None:
        factory = _honcho_client_module().get_honcho_client

    def search_client(config: Any) -> Any:
        client = factory(config)
        http = getattr(client, "_http", None)
        if http is None or not hasattr(http, "max_retries"):
            return client
        client = copy.copy(client)
        client._http = copy.copy(http)
        client._http.max_retries = 0
        client._http.timeout = SEARCH_TIMEOUT_SECONDS
        return client

    return search_client


def _search_error_message(exc: BaseException) -> str:
    status = getattr(exc, "status", None)
    if status == 504:
        return (
            "Honcho stopped this search at its time limit (DB_SEARCH_STATEMENT_TIMEOUT_MS on the server). "
            "Search this session, or use fewer, more specific words."
        )
    if not status and type(exc).__name__ in {"TimeoutError", "ReadTimeout"}:
        return (
            f"Honcho didn't finish this search within {SEARCH_TIMEOUT_SECONDS} seconds. "
            "Search this session, or use fewer, more specific words."
        )
    return _safe_error(exc)


def _workbench_target(request: SnapshotRequest, **factories: Any) -> tuple:
    result, config, client, session = _prepare_read(
        request, config_factory=factories.get("config_factory"),
        client_factory=_isolated_client_factory(factories),
        session_metadata_loader=factories.get("session_metadata_loader"),
    )
    observer = scope = None
    observer_id, observed_id = _memory_relationship(config) if config is not None else (None, None)
    result["target"] = {
        "workspace_id": result.get("workspace_id"),
        "session_id": result.get("session_id"),
        "observer_id": observer_id,
        "observed_id": observed_id,
    }
    if session is not None:
        try:
            peers = {str(peer.id): peer for peer in session.peers()}
            observer_id, observed_id = result["target"]["observer_id"], result["target"]["observed_id"]
            if observer_id not in peers or observed_id not in peers:
                raise ValueError("The configured observer and user must be attached to the Honcho session.")
            observer = peers[observer_id]
            scope = observer.conclusions_of(observed_id)
        except Exception as exc:
            _workbench_error(result, exc)
    return result, client, observer, scope


def _workbench_error(result: dict, exc: Exception, state: str = "unavailable") -> dict:
    result.update(ok=False, state=state)
    result["errors"].append({"scope": "memory", "message": _safe_error(exc)})
    return result


def _checked_conclusion(item: Any, result: dict, *, expected_id: str | None = None, session_only: bool = False) -> dict:
    payload = _conclusion_payload(item, result["session_id"])
    target = result["target"]
    if (not payload["id"] or payload["observer_id"] != target["observer_id"]
            or payload["observed_id"] != target["observed_id"]
            or (expected_id is not None and payload["id"] != expected_id)
            or (session_only and payload["source_session_id"] != target["session_id"])):
        raise ValueError("Honcho returned a conclusion outside the requested identity or scope.")
    return payload


def _collect_conclusion_search(request: ConclusionSearchRequest, **factories: Any) -> dict:
    result, _client, _observer, scope = _workbench_target(request, **factories)
    result.update(items=[], total=None, query=request.query, scope=request.scope)
    if scope is None:
        return result
    try:
        operation = getattr(scope, "query", None)
        if not callable(operation) or not _supports_parameter(operation, "filters"):
            return _workbench_error(result, ValueError("This SDK cannot safely scope conclusion search."), "unsupported_sdk")
        items = operation(request.query, top_k=request.limit,
                          filters={"session_id": result["session_id"]} if request.scope == "current" else {})
        if not isinstance(items, list) or len(items) > request.limit:
            raise ValueError("Honcho returned a malformed or unbounded conclusion search.")
        result["items"] = [_checked_conclusion(item, result, session_only=request.scope == "current") for item in items]
    except Exception as exc:
        _workbench_error(result, exc)
    return result


def _openapi_document(client: Any) -> dict[str, Any] | None:
    # Version metadata has no creating SDK helper. The selected SDK transport
    # preserves host authentication. Unknown servers never receive new flags.
    try:
        document = client._http.get("/openapi.json", timeout=3)
    except Exception:
        return None
    return document if isinstance(document, dict) else None


def _document_version(document: dict[str, Any] | None) -> tuple[int, int, int] | None:
    info = document.get("info") if isinstance(document, dict) else None
    version = info.get("version", "") if isinstance(info, dict) else ""
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:[-+].*)?", version) if isinstance(version, str) else None
    return cast(tuple[int, int, int], tuple(map(int, match.groups()))) if match else None


def _server_version(client: Any) -> tuple[int, int, int] | None:
    return _document_version(_openapi_document(client))


def _server_supports_evidence(client: Any) -> bool:
    version = _server_version(client)
    return bool(version and version >= (3, 2, 0))


CITATIONS_MIN_SERVER = (3, 5, 0)


def _server_has_citations(document: dict[str, Any] | None) -> bool:
    """Honcho 3.5 message citations, from schema evidence first.

    A server built from Honcho's main branch reports the last release while
    carrying some of the next one, so the published model decides first.
    """

    node: Any = document
    for key in ("components", "schemas", "Conclusion", "properties"):
        node = node.get(key) if isinstance(node, dict) else None
    if isinstance(node, dict) and "source_message_ids" in node:
        return True
    version = _document_version(document)
    return bool(version and version >= CITATIONS_MIN_SERVER)


def _sdk_reads_citations(client: Any) -> bool:
    """The client's own SDK keeps `source_message_ids` (honcho-ai 2.8+)."""

    package = type(client).__module__.rpartition(".")[0]
    try:
        conclusion = getattr(importlib.import_module(f"{package}.conclusions"), "Conclusion", None) if package else None
        return conclusion is not None and "source_message_ids" in inspect.signature(conclusion).parameters
    except Exception:
        return False


MAX_CITED_MESSAGES = 10


def _read_cited_messages(client: Any, item: dict[str, Any], result: dict[str, Any]) -> list[dict[str, Any]]:
    """Read an explicit conclusion's cited messages, in citation order.

    Each is an exact, non-creating message read in the conclusion's own
    session. One missing or failed message is reported, not fatal.
    """

    session_id = item.get("source_session_id")
    cited = item.get("source_message_ids") or []
    if not cited:
        return []
    if not session_id:
        result["errors"].append({"scope": "provenance.citations", "message": "The conclusion has no session to read its cited messages from."})
        return []
    session = _session_handle(client, session_id)
    get_message = getattr(session, "get_message", None)
    if not callable(get_message):
        raise RuntimeError("Installed honcho-ai cannot read a single message.")
    messages = []
    for message_id in cited[:MAX_CITED_MESSAGES]:
        try:
            payload = _message_payload(get_message(message_id))
            if payload["id"] != message_id or payload["session_id"] != session_id:
                raise ValueError("Honcho returned a different message than the one cited.")
            messages.append(payload)
        except Exception as exc:
            result["errors"].append({"scope": "provenance.citations", "message": _safe_error(exc)})
    return messages


def _workbench_capabilities(client: Any, observer: Any, scope: Any) -> dict:
    listing = getattr(scope, "list", None)
    chat = getattr(observer, "chat", None)
    exact_read = callable(listing) and _supports_parameter(listing, "filters")
    return {
        "conclusion_search": callable(getattr(scope, "query", None)) and _supports_parameter(scope.query, "filters"),
        "conclusion_detail": exact_read,
        "correction": exact_read and callable(getattr(scope, "create", None)),
        "ask": callable(chat) and all(_supports_parameter(chat, p) for p in ("target", "session", "reasoning_level")),
        "ask_evidence": callable(chat) and _supports_parameter(chat, "include_evidence") and _server_supports_evidence(client),
    }


def _collect_capabilities(request: SnapshotRequest, **factories: Any) -> dict:
    result, client, observer, scope = _workbench_target(request, **factories)
    flags = _workbench_capabilities(client, observer, scope)
    result.update(capabilities=flags, reasons={
        name: "The selected backend does not expose the required safe SDK/server capability. Existing memory browsing remains available."
        for name, available in flags.items() if not available
    })
    return result


def _read_exact_conclusion(scope: Any, conclusion_id: str, result: dict) -> dict:
    operation = getattr(scope, "list", None)
    if not callable(operation) or not _supports_parameter(operation, "filters"):
        raise ValueError("This SDK cannot read an exact conclusion safely.")
    page = operation(page=1, size=1, filters={"id": conclusion_id})
    items = getattr(page, "items", None)
    if not isinstance(items, list) or len(items) != 1:
        raise ValueError("This conclusion is missing or is outside the configured peer relationship.")
    return _checked_conclusion(items[0], result, expected_id=conclusion_id)


def _collect_conclusion_detail(request: ConclusionDetailRequest, **factories: Any) -> dict:
    result, client, _observer, scope = _workbench_target(request, **factories)
    result.update(
        item=None, parents=[], derived=[], cited_messages=[],
        capabilities={"parents": False, "derived": False, "citations": False},
        truncated=False, citations_truncated=False,
    )
    if scope is None:
        return result
    try:
        item = _read_exact_conclusion(scope, request.conclusion_id, result)
        result["item"] = item
    except Exception as exc:
        return _workbench_error(result, exc)
    document = _openapi_document(client)
    version = _document_version(document)
    # Cited messages (Honcho 3.5, honcho-ai 2.8). Without both, an absent
    # list means "unknown", never "none cited".
    if _sdk_reads_citations(client) and _server_has_citations(document):
        result["capabilities"]["citations"] = True
        try:
            result["cited_messages"] = _read_cited_messages(client, item, result)
            result["citations_truncated"] = bool(
                item["source_message_ids_truncated"] or len(item["source_message_ids"] or []) > MAX_CITED_MESSAGES
            )
        except Exception as exc:
            result["errors"].append({"scope": "provenance.citations", "message": _safe_error(exc)})
    # Older SDKs still get a useful exact-record inspector, without invented
    # parentage. Only follow a single bounded level on known new servers.
    if not callable(getattr(scope, "derived", None)) or not (version and version >= (3, 2, 0)):
        if result["errors"]:
            result["state"] = "partial"
        return result
    result["capabilities"].update(parents=item["source_ids"] is not None, derived=True)
    for parent_id in (item["source_ids"] or [])[:10]:
        try:
            result["parents"].append(_read_exact_conclusion(scope, parent_id, result))
        except Exception as exc:
            result["errors"].append({"scope": "provenance.parent", "message": _safe_error(exc)})
    result["truncated"] = bool(item["source_ids_truncated"] or len(item["source_ids"] or []) > 10)
    try:
        page = scope.derived(request.conclusion_id, page=1, size=10)
        items = getattr(page, "items", None)
        if not isinstance(items, list) or len(items) > 10:
            raise ValueError("Malformed derived conclusion page.")
        for child in items:
            payload = _checked_conclusion(child, result)
            if request.conclusion_id not in (payload["source_ids"] or []):
                raise ValueError("Honcho returned an unrelated derived conclusion.")
            result["derived"].append(payload)
        result["truncated"] |= int(getattr(page, "total", len(items))) > len(items)
    except Exception as exc:
        result["errors"].append({"scope": "provenance.derived", "message": _safe_error(exc)})
    if result["errors"]:
        result["state"] = "partial"
    return result


def _collect_ask(request: AskRequest, **factories: Any) -> dict:
    result, client, observer, scope = _workbench_target(request, **factories)
    target = result.get("target") or {}
    whose = (
        "The user's own memory"
        if target.get("observer_id") and target.get("observer_id") == target.get("observed_id")
        else "The configured agent's memory of the user"
    )
    result.update(answer="", evidence=None, query=request.query, scope=request.scope,
                  scope_explanation=f"{whose}, limited to this Honcho session." if request.scope == "session" else f"{whose}, across this workspace's sessions.")
    if scope is None:
        return result
    flags = _workbench_capabilities(client, observer, scope)
    if not flags["ask"] or (request.include_evidence and not flags["ask_evidence"]):
        return _workbench_error(result, ValueError("The selected SDK/server cannot provide the requested reasoning capability."), "unsupported_sdk")
    try:
        client._http.timeout = 85
        kwargs = {"target": result["target"]["observed_id"],
                  "session": result["session_id"] if request.scope == "session" else None,
                  "reasoning_level": request.reasoning_level}
        if request.include_evidence:
            kwargs["include_evidence"] = True
        response = observer.chat(request.query, **kwargs)
        answer = getattr(response, "content", response)
        if answer is not None and not isinstance(answer, str):
            raise ValueError("Honcho returned a malformed answer.")
        result["answer"] = (answer or "")[:MAX_MESSAGE_CONTENT_CHARS]
        result["answer_truncated"] = len(answer or "") > MAX_MESSAGE_CONTENT_CHARS
        evidence = getattr(response, "evidence", None)
        if request.include_evidence and evidence is not None:
            try:
                result["evidence"] = _reasoning_evidence(evidence, result, request.scope == "session")
            except Exception as exc:
                result["errors"].append({"scope": "evidence", "message": _safe_error(exc)})
        elif request.include_evidence:
            result["errors"].append({"scope": "evidence", "message": "The server returned no evidence for this answer."})
        if result["errors"]:
            result["state"] = "partial"
    except Exception as exc:
        _workbench_error(result, exc)
    return result


def _reasoning_evidence(evidence: Any, result: dict, session_only: bool) -> dict:
    conclusions, messages, calls = [], [], []
    for item in list(getattr(evidence, "conclusions", []))[:20]:
        if any(getattr(item, key, None) not in (None, result["target"][key]) for key in ("observer_id", "observed_id")):
            result["errors"].append({"scope": "evidence", "message": "Evidence outside the configured peer relationship was omitted."})
            continue
        if session_only and getattr(item, "session_id", None) != result["session_id"]:
            result["errors"].append({"scope": "evidence", "message": "Evidence outside the requested session was omitted."})
            continue
        # Pre-3.2.1 evidence lacks peer attribution. Preserve unknowns instead
        # of guessing from the question's target.
        conclusions.append({
            "id": str(item.id), "content": str(item.content)[:MAX_MESSAGE_CONTENT_CHARS],
            "observer_id": getattr(item, "observer_id", None), "observed_id": getattr(item, "observed_id", None),
            "source_session_id": getattr(item, "session_id", None), "level": str(item.level),
            "belongs_to_current_session": getattr(item, "session_id", None) == result["session_id"],
            "content_truncated": len(str(item.content)) > MAX_MESSAGE_CONTENT_CHARS,
            "created_at": _iso(item.created_at), "source_ids": list(getattr(item, "source_ids", []))[:20],
        })
    for item in list(getattr(evidence, "messages", []))[:20]:
        if session_only and item.session_id != result["session_id"]:
            result["errors"].append({"scope": "evidence", "message": "Evidence outside the requested session was omitted."})
            continue
        messages.append({"id": str(item.id), "session_id": str(item.session_id), "peer_id": str(item.peer_id),
                         "created_at": _iso(item.created_at)})
    for item in list(getattr(evidence, "tool_calls", []))[:20]:
        calls.append({"tool_name": str(item.tool_name)[:256], "tool_input": _safe_json(item.tool_input)})
    return {"conclusions": conclusions, "messages": messages, "tool_calls": calls,
            "reasoning_trace_id": str(getattr(evidence, "reasoning_trace_id", "") or "")[:256] or None,
            "truncated": any(len(getattr(evidence, name, [])) > 20 for name in ("conclusions", "messages", "tool_calls"))}


def _collect_correction_ticket(request: CorrectionTicketRequest, **factories: Any) -> dict:
    result, client, observer, scope = _workbench_target(request, **factories)
    result.update(ticket=None, content=request.content)
    if scope is None:
        return result
    if not _workbench_capabilities(client, observer, scope)["correction"]:
        return _workbench_error(result, ValueError("This SDK cannot create and verify corrections."), "unsupported_sdk")
    try:
        if request.source_conclusion_id:
            _read_exact_conclusion(scope, request.source_conclusion_id, result)
        now = time.time()
        token = secrets.token_urlsafe(24)
        with _upload_ticket_lock:
            expired = [key for key, value in _correction_tickets.items() if value["expires_at"] <= now]
            for key in expired:
                _correction_tickets.pop(key)
            if len(_correction_tickets) >= 128:
                raise ValueError("Too many pending confirmations. Wait two minutes and retry.")
            _correction_tickets[token] = {
                "focus": {key: getattr(request, key) for key in SnapshotRequest.model_fields},
                "target": dict(result["target"]), "content": request.content,
                "source_conclusion_id": request.source_conclusion_id,
                "expires_at": now + 120,
            }
        result.update(ticket=token, state="ready")
    except Exception as exc:
        _workbench_error(result, exc)
    return result


def _collect_correction(request: CorrectionRequest, **factories: Any) -> dict:
    result = _operation_base(request)
    result.update(verified=False, outcome="rejected", item=None)
    # Consume inside the profile-bound worker, before any mutation. A ticket
    # cannot be replayed after a timeout or by another focused conversation.
    with _upload_ticket_lock:
        ticket = _correction_tickets.pop(request.ticket, None)
    if ticket is None or ticket["expires_at"] <= time.time():
        return _workbench_error(result, ValueError("The confirmation expired or was already used."), "ticket_expired")
    focus = {key: getattr(request, key) for key in SnapshotRequest.model_fields}
    if ticket["focus"] != focus:
        return _workbench_error(result, ValueError("The confirmation belongs to a different conversation or profile."), "ticket_mismatch")
    prepared, _client, _observer, scope = _workbench_target(request, **factories)
    result.update(prepared)
    if scope is None:
        return result
    if ticket["target"] != result["target"]:
        return _workbench_error(result, ValueError("The memory target changed after confirmation."), "ticket_mismatch")
    try:
        if ticket["source_conclusion_id"]:
            _read_exact_conclusion(scope, ticket["source_conclusion_id"], result)
    except Exception as exc:
        return _workbench_error(result, exc)
    try:
        result["outcome"] = "unknown"
        created = scope.create([{"content": ticket["content"], "session_id": result["session_id"]}])
        if not isinstance(created, list) or len(created) != 1:
            raise ValueError("Honcho did not return one created conclusion.")
        item = _checked_conclusion(created[0], result, session_only=True)
        readback = _read_exact_conclusion(scope, item["id"], result)
        if readback["content"] != ticket["content"] or readback["source_session_id"] != result["session_id"]:
            raise ValueError("Correction readback did not match the confirmed content and session.")
        result.update(ok=True, verified=True, outcome="verified", state="verified", item=readback)
    except Exception as exc:
        _workbench_error(result, ValueError(f"{_safe_error(exc)} The correction may have been saved. Inspect Conclusions before adding it again."), "outcome_unknown")
    return result


# Honcho 3.3 agents that read `custom_instructions`, in resolution order of
# src/utils/config_helpers.py. peer_card never falls back to the shared value:
# Honcho adds it to the dream instructions instead.
INSTRUCTION_MODULES = ("reasoning", "summary", "dialectic", "dream", "peer_card")
INSTRUCTIONS_MIN_SERVER = (3, 3, 0)
MAX_INSTRUCTION_CHARS = 8_000


def _instruction_values(configuration: Any) -> dict[str, Any]:
    """One level's stored values. None is unset, "" is an explicit none."""

    if configuration is None:
        configuration = {}
    if not isinstance(configuration, dict):
        raise ValueError("Honcho returned a malformed configuration.")
    values = {"shared": configuration.get("custom_instructions")}
    for module in INSTRUCTION_MODULES:
        section = configuration.get(module)
        values[module] = section.get("custom_instructions") if isinstance(section, dict) else None
    return values


def _instruction(text: str | None, source: str | None) -> dict[str, Any]:
    cleaned = (text or "").strip()
    return {
        "text": cleaned[:MAX_INSTRUCTION_CHARS] or None,
        "text_truncated": len(cleaned) > MAX_INSTRUCTION_CHARS,
        "source": source,
        # A level set "" on purpose: no instructions, and no fallback.
        "off": source is not None and not cleaned,
    }


def _resolve_instruction(levels: list[tuple[str, dict[str, Any]]], module: str) -> dict[str, Any]:
    """Mirror Honcho 3.3's resolve_custom_instructions().

    The most specific level that sets a value wins. Within a level the
    module's own value beats the shared one. Non-strings are ignored, as
    Honcho does.
    """

    for level_name, level in levels:
        value, source = level.get(module), f"{level_name}.{module}"
        if value is None and module != "peer_card":
            value, source = level.get("shared"), f"{level_name}.shared"
        if isinstance(value, str):
            return _instruction(value, source)
    return _instruction(None, None)


def _exact_configuration(client: Any, path: str, resource_id: str) -> Any:
    items = _raw_list_page(client, path, {"id": resource_id})["items"]
    if len(items) != 1 or not isinstance(items[0], dict) or items[0].get("id") != resource_id:
        raise RuntimeError("Honcho did not return exactly the requested record.")
    return items[0].get("configuration")


def _collect_instructions(request: InstructionsRequest, **factories: Any) -> dict[str, Any]:
    result, _config, client, current_session = _prepare_read(
        request,
        config_factory=factories.get("config_factory"),
        client_factory=factories.get("client_factory"),
        session_metadata_loader=factories.get("session_metadata_loader"),
    )
    result.update(
        capabilities={"instructions": False},
        reason=None,
        server_version=None,
        configured=False,
        shared=None,
        agents=[],
        across_sessions=None,
    )
    if current_session is None:
        return result

    version = _server_version(client)
    result["server_version"] = ".".join(map(str, version)) if version else None
    # Older servers store these keys without using them, so showing them would
    # describe instructions no agent follows.
    if version is None:
        result["reason"] = "Couldn't confirm this Honcho server's version."
        return result
    if version < INSTRUCTIONS_MIN_SERVER:
        result["reason"] = f"Custom instructions need Honcho 3.3.0 or later. This server runs {result['server_version']}."
        return result
    result["capabilities"]["instructions"] = True

    levels: dict[str, dict[str, Any]] = {}
    for level, read in (
        ("session", lambda: _exact_configuration(client, _sessions_list_path(client), result["session_id"])),
        ("workspace", lambda: _exact_configuration(client, WORKSPACES_LIST_PATH, result["workspace_id"])),
    ):
        try:
            levels[level] = _instruction_values(read())
        except Exception as exc:
            result["errors"].append({"scope": f"instructions.{level}", "message": _safe_error(exc)})
    if len(levels) != 2:
        # A missing level could hide the value that wins. Report what failed
        # rather than a resolution that may be wrong.
        result.update(ok=False, state="unavailable")
        return result

    ordered = [("session", levels["session"]), ("workspace", levels["workspace"])]
    result["configured"] = any(isinstance(value, str) for level in levels.values() for value in level.values())
    shared = next(((name, level["shared"]) for name, level in ordered if isinstance(level["shared"], str)), None)
    result["shared"] = _instruction(shared[1], f"{shared[0]}.shared") if shared else _instruction(None, None)
    result["agents"] = [{"module": module, **_resolve_instruction(ordered, module)} for module in INSTRUCTION_MODULES]
    # Workspace-wide questions have no session, so Honcho resolves them from
    # the workspace level only.
    result["across_sessions"] = {"module": "dialectic", **_resolve_instruction([ordered[1]], "dialectic")}
    return result


# ── Session settings ─────────────────────────────────────────────────────────
# Honcho resolves each switch per message: message, then session, then
# workspace, then the server's defaults (get_configuration() in
# src/utils/config_helpers.py). The switches gate what the deriver, summarizer
# and dreamer write from new messages. They never hide stored memory.
#
# A session update merges top-level keys only. Sending {"reasoning": {...}}
# replaces the whole stored `reasoning` section, so every write rebuilds a
# section from the values the server just returned, changing one field.
LEARNING_FIELDS = {
    "reasoning": ("reasoning", "enabled"),
    "summary": ("summary", "enabled"),
    "dream": ("dream", "enabled"),
    "peer_card": ("peer_card", "create"),
}
# 3.0.0 renamed the session's `deriver` section to `reasoning`. The session-peer
# semantics this relies on are older: adding an active member again keeps its
# stored settings (Hermes adds both peers every time it opens a session), and
# a session-peer update merges the fields it is sent.
SETTINGS_MIN_SERVER = (3, 0, 0)
# Honcho's own members that back a scope. Their settings belong to Honcho.
SCOPE_PEER_PREFIX = "scope."
SETTINGS_TICKET_TTL_SECONDS = 120


def _settings_transport(client: Any) -> Any:
    http = getattr(client, "_http", None)
    if not all(callable(getattr(http, name, None)) for name in ("get", "post", "put")):
        raise RuntimeError("Installed honcho-ai has no transport for session settings.")
    return http


def _session_root(client: Any, session_id: str) -> str:
    workspace_id = _clean(getattr(client, "workspace_id", None))
    if not workspace_id:
        raise RuntimeError("The Honcho client has no workspace.")
    return f"/v3/workspaces/{quote(workspace_id, safe='')}/sessions/{quote(session_id, safe='')}"


def _optional_bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _choice(value: bool | None, unset: str) -> str:
    return unset if value is None else "on" if value else "off"


def _configuration_dict(value: Any, what: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"Honcho returned a malformed {what} configuration.")
    return value


def _explicit_learning(configuration: dict[str, Any]) -> dict[str, bool | None]:
    """The switches this plugin writes, exactly as stored on one level."""

    values: dict[str, bool | None] = {}
    for key, (section, field) in LEARNING_FIELDS.items():
        part = configuration.get(section)
        values[key] = _optional_bool(part.get(field)) if isinstance(part, dict) else None
    return values


def _effective_learning(configuration: dict[str, Any]) -> dict[str, bool | None]:
    """One level's switches as Honcho reads them.

    Mirrors normalize_configuration_dict(): an explicit reasoning.enabled wins,
    then the legacy deriver.enabled, then a legacy skip_deriver of true.
    """

    values = _explicit_learning(configuration)
    if values["reasoning"] is None:
        legacy = configuration.get("deriver")
        if isinstance(legacy, dict) and isinstance(legacy.get("enabled"), bool):
            values["reasoning"] = legacy["enabled"]
        elif configuration.get("skip_deriver") is True:
            values["reasoning"] = False
    return values


def _learning_payload(session_configuration: dict[str, Any], workspace: dict[str, bool | None] | None) -> list[dict[str, Any]]:
    explicit = _explicit_learning(session_configuration)
    session = _effective_learning(session_configuration)
    rows = []
    for key in LEARNING_FIELDS:
        workspace_value = None if workspace is None else workspace[key]
        if session[key] is not None:
            effective, source = session[key], "session"
        elif workspace is None:
            effective, source = None, "unknown"
        elif workspace_value is not None:
            effective, source = workspace_value, "workspace"
        else:
            # Honcho ships with every switch on, but an operator can change
            # the server's defaults, and the API does not report them.
            effective, source = None, "server"
        rows.append({
            "key": key,
            "choice": _choice(explicit[key], "inherit"),
            "session": explicit[key],
            # An older setting on this session still decides the value.
            "legacy": explicit[key] is None and session[key] is not None,
            "workspace": workspace_value,
            "effective": effective,
            "source": source,
        })
    return rows


def _read_settings_peers(http: Any, root: str, config: Any) -> tuple[list[dict[str, Any]], bool]:
    page = http.get(f"{root}/peers")
    items = page.get("items") if isinstance(page, dict) else None
    if not isinstance(items, list):
        raise RuntimeError("Honcho returned a malformed session peer list.")
    members: dict[str, bool | None] = {}
    for item in items:
        peer_id = item.get("id") if isinstance(item, dict) else None
        if not isinstance(peer_id, str):
            raise RuntimeError("Honcho returned a malformed session peer.")
        if peer_id.startswith(SCOPE_PEER_PREFIX):
            continue
        if not re.fullmatch(PEER_ID_PATTERN, peer_id):
            raise RuntimeError("Honcho returned a session peer with an unexpected ID.")
        peer_configuration = item.get("configuration")
        members[peer_id] = _optional_bool(peer_configuration.get("observe_me")) if isinstance(peer_configuration, dict) else None

    user_peer, ai_peer = getattr(config, "peer_name", None), getattr(config, "ai_peer", None)
    ordered = sorted(members, key=lambda peer: (peer != user_peer, peer != ai_peer, peer))
    total = page.get("total")
    truncated = len(ordered) > MAX_SETTINGS_PEERS or (type(total) is int and total > len(items))
    peers = []
    for peer_id in ordered[:MAX_SETTINGS_PEERS]:
        stored = http.get(f"{root}/peers/{quote(peer_id, safe='')}/config")
        if not isinstance(stored, dict):
            raise RuntimeError("Honcho returned a malformed session peer configuration.")
        observe_me, observe_others = _optional_bool(stored.get("observe_me")), _optional_bool(stored.get("observe_others"))
        peer_observe_me = members[peer_id]
        peers.append({
            "id": peer_id,
            "role": "user" if peer_id == user_peer else "ai" if peer_id == ai_peer else "peer",
            "observe_me": observe_me,
            "observe_others": observe_others,
            "peer_observe_me": peer_observe_me,
            # get_effective_observe_me(): the session's value, then the
            # peer's own, then on.
            "effective_observe_me": observe_me if observe_me is not None else peer_observe_me if peer_observe_me is not None else True,
            "observe_me_source": "session" if observe_me is not None else "peer" if peer_observe_me is not None else "default",
            # Unset means off: Honcho adds a peer as an observer only when
            # its session value is true.
            "effective_observe_others": observe_others is True,
            "observe_others_source": "session" if observe_others is not None else "unset",
        })
    return peers, truncated


def _settings_revision(session_configuration: dict[str, Any] | None, peers: list[dict[str, Any]] | None) -> str:
    """Fingerprint of everything a save could overwrite."""

    canonical = json.dumps(
        {
            "session": session_configuration,
            "peers": None if peers is None else [[peer["id"], peer["observe_me"], peer["observe_others"]] for peer in peers],
        },
        sort_keys=True, separators=(",", ":"), default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _settings_capabilities(version: tuple[int, int, int] | None) -> tuple[dict[str, bool], dict[str, str]]:
    if version is None:
        reason = "Couldn't confirm this Honcho server's version, so these settings are read-only."
        return {"learning": False, "observation": False}, {"learning": reason, "observation": reason}
    if version >= SETTINGS_MIN_SERVER:
        return {"learning": True, "observation": True}, {}
    reason = f"Changing these needs Honcho 3.0.0 or later. This server runs {'.'.join(map(str, version))}."
    return {"learning": False, "observation": False}, {"learning": reason, "observation": reason}


def _settings_base(result: dict[str, Any], config: Any) -> None:
    result.update(
        capabilities={"learning": False, "observation": False},
        reasons={},
        server_version=None,
        revision=None,
        learning=[],
        peers=[],
        peers_truncated=False,
        queue=None,
        user_peer=getattr(config, "peer_name", None) if config is not None else None,
        ai_peer=getattr(config, "ai_peer", None) if config is not None else None,
    )


def _load_settings(result: dict[str, Any], config: Any, client: Any, current_session: Any) -> dict[str, Any]:
    """Fill `result` with the session's settings. Each read degrades alone.

    Returns the raw values a save needs. A key is None when its read failed.
    """

    state: dict[str, Any] = {"session_configuration": None, "peers": None}
    version = _server_version(client)
    result["server_version"] = ".".join(map(str, version)) if version else None
    capabilities, reasons = _settings_capabilities(version)

    def fail(scope: str, exc: Exception) -> None:
        result["errors"].append({"scope": f"settings.{scope}", "message": _safe_error(exc)})

    try:
        http = _settings_transport(client)
        root = _session_root(client, result["session_id"])
    except Exception as exc:
        fail("transport", exc)
        result.update(ok=False, state="unsupported_sdk", capabilities={"learning": False, "observation": False})
        return state

    try:
        state["session_configuration"] = _configuration_dict(
            _exact_configuration(client, _sessions_list_path(client), result["session_id"]), "session"
        )
    except Exception as exc:
        fail("session", exc)
    workspace = None
    try:
        workspace = _effective_learning(
            _configuration_dict(_exact_configuration(client, WORKSPACES_LIST_PATH, result["workspace_id"]), "workspace")
        )
    except Exception as exc:
        fail("workspace", exc)
    try:
        state["peers"], result["peers_truncated"] = _read_settings_peers(http, root, config)
    except Exception as exc:
        fail("peers", exc)
    try:
        queue_status = getattr(current_session, "queue_status", None)
        if not callable(queue_status):
            raise RuntimeError("Installed honcho-ai does not expose session queue status.")
        result["queue"] = _queue_payload(queue_status())
    except Exception as exc:
        fail("queue", exc)

    if state["session_configuration"] is None:
        capabilities["learning"] = False
        reasons["learning"] = "Couldn't read this session's settings."
    else:
        result["learning"] = _learning_payload(state["session_configuration"], workspace)
    if state["peers"] is None:
        capabilities["observation"] = False
        reasons["observation"] = "Couldn't read this session's peers."
    else:
        result["peers"] = state["peers"]

    result.update(capabilities=capabilities, reasons=reasons)
    result["revision"] = _settings_revision(state["session_configuration"], state["peers"])
    if state["session_configuration"] is None and state["peers"] is None:
        result.update(ok=False, state="unavailable")
    elif result["errors"]:
        result["state"] = "partial"
    return state


def _collect_session_settings(request: SessionSettingsRequest, **factories: Any) -> dict[str, Any]:
    result, config, client, current_session = _prepare_read(
        request,
        config_factory=factories.get("config_factory"),
        client_factory=factories.get("client_factory"),
        session_metadata_loader=factories.get("session_metadata_loader"),
    )
    _settings_base(result, config)
    if current_session is not None:
        _load_settings(result, config, client, current_session)
    return result


def _settings_target(request: SnapshotRequest, **factories: Any) -> tuple:
    result, config, client, current_session = _prepare_read(
        request,
        config_factory=factories.get("config_factory"),
        client_factory=_isolated_client_factory(factories),
        session_metadata_loader=factories.get("session_metadata_loader"),
    )
    _settings_base(result, config)
    result["target"] = {"workspace_id": result.get("workspace_id"), "session_id": result.get("session_id")}
    return result, config, client, current_session


def _plan_settings_changes(learning: dict[str, str], observation: dict[str, dict[str, str | None]], result: dict[str, Any], state: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate requested values against what Honcho returned. Drops no-ops."""

    planned: list[dict[str, Any]] = []
    if learning:
        if not result["capabilities"]["learning"]:
            raise ValueError(result["reasons"].get("learning") or "These settings can't be changed here.")
        stored = _explicit_learning(state["session_configuration"])
        for key, choice in learning.items():
            current = _choice(stored[key], "inherit")
            if current != choice:
                planned.append({"id": f"learning.{key}", "kind": "learning", "key": key, "from": current, "to": choice})
    if observation:
        if not result["capabilities"]["observation"]:
            raise ValueError(result["reasons"].get("observation") or "These settings can't be changed here.")
        peers = {peer["id"]: peer for peer in state["peers"]}
        for peer_id, change in observation.items():
            peer = peers.get(peer_id)
            if peer is None:
                raise ValueError(f"{peer_id} isn't a peer in this session.")
            for field in ("observe_me", "observe_others"):
                choice = change.get(field)
                current = _choice(peer[field], "unset")
                if choice is not None and current != choice:
                    planned.append({"id": f"observation.{peer_id}.{field}", "kind": "observation", "peer_id": peer_id, "field": field, "from": current, "to": choice})
    return planned


def _settings_error(result: dict[str, Any], message: str, state: str) -> dict[str, Any]:
    result.update(ok=False, state=state)
    result["errors"].append({"scope": "settings", "message": message})
    return result


def _collect_session_settings_ticket(request: SessionSettingsTicketRequest, **factories: Any) -> dict[str, Any]:
    result, config, client, current_session = _settings_target(request, **factories)
    result.update(ticket=None, changes=[])
    if current_session is None:
        return result
    if not request.has_changes():
        return _settings_error(result, "There are no changes to save.", "rejected")
    state = _load_settings(result, config, client, current_session)
    if not result["ok"]:
        return result
    if result["revision"] != request.revision:
        return _settings_error(result, "These settings changed after you opened them. Review the current values, then save again.", "stale")
    learning: dict[str, str] = {str(key): str(value) for key, value in request.learning.items()}
    observation = {peer: change.model_dump() for peer, change in request.observation.items()}
    try:
        planned = _plan_settings_changes(learning, observation, result, state)
    except ValueError as exc:
        return _settings_error(result, _safe_error(exc), "rejected")
    if not planned:
        return _settings_error(result, "Nothing to save. These settings already have the values you chose.", "rejected")
    now = time.time()
    token = secrets.token_urlsafe(24)
    with _upload_ticket_lock:
        for key in [key for key, value in _settings_tickets.items() if value["expires_at"] <= now]:
            _settings_tickets.pop(key)
        if len(_settings_tickets) >= 128:
            return _settings_error(result, "Too many pending confirmations. Wait two minutes and retry.", "rejected")
        _settings_tickets[token] = {
            "focus": {key: getattr(request, key) for key in SnapshotRequest.model_fields},
            "target": dict(result["target"]),
            "revision": request.revision,
            "learning": learning,
            "observation": observation,
            "expires_at": now + SETTINGS_TICKET_TTL_SECONDS,
        }
    result.update(ticket=token, state="ready", changes=planned)
    return result


def _session_configuration_patch(stored: dict[str, Any], changes: list[dict[str, Any]]) -> dict[str, Any]:
    """Whole sections to send, each rebuilt from the stored section."""

    patch: dict[str, Any] = {}
    for change in changes:
        section_name, field = LEARNING_FIELDS[change["key"]]
        if section_name not in patch:
            current = stored.get(section_name)
            patch[section_name] = dict(current) if isinstance(current, dict) else {}
        if change["to"] == "inherit":
            patch[section_name].pop(field, None)
        else:
            patch[section_name][field] = change["to"] == "on"
    return patch


def _stored_value(change: dict[str, Any], learning: list[dict[str, Any]], peers: list[dict[str, Any]]) -> str | None:
    if change["kind"] == "learning":
        row = next((row for row in learning if row["key"] == change["key"]), None)
        return None if row is None else row["choice"]
    peer = next((peer for peer in peers if peer["id"] == change["peer_id"]), None)
    return None if peer is None else _choice(peer[change["field"]], "unset")


def _collect_session_settings_save(request: SessionSettingsSaveRequest, **factories: Any) -> dict[str, Any]:
    result = _operation_base(request)
    result.update(outcome="rejected", verified=False, changes=[])
    # Consume before any read or write. A ticket can't be replayed after a
    # timeout or by another focused conversation.
    with _upload_ticket_lock:
        ticket = _settings_tickets.pop(request.ticket, None)
    if ticket is None or ticket["expires_at"] <= time.time():
        return _settings_error(result, "The confirmation expired or was already used.", "ticket_expired")
    if ticket["focus"] != {key: getattr(request, key) for key in SnapshotRequest.model_fields}:
        return _settings_error(result, "The confirmation belongs to a different conversation or profile.", "ticket_mismatch")

    prepared, config, client, current_session = _settings_target(request, **factories)
    result.update(prepared)
    result.update(outcome="rejected", verified=False, changes=[])
    # A session update is get-or-create on the server. Never send one unless
    # the session was found again just now.
    if current_session is None:
        return result
    if ticket["target"] != result["target"]:
        return _settings_error(result, "The Honcho session changed after confirmation. Nothing was saved.", "ticket_mismatch")
    state = _load_settings(result, config, client, current_session)
    if not result["ok"] or state["session_configuration"] is None or (ticket["observation"] and state["peers"] is None):
        message = result["errors"][0]["message"] if result["errors"] else "Couldn't read the current settings."
        return _settings_error(result, f"{message} Nothing was saved.", "unavailable")
    if result["revision"] != ticket["revision"]:
        return _settings_error(result, "These settings changed after you reviewed them. Nothing was saved. Review the current values, then save again.", "stale")
    try:
        planned = _plan_settings_changes(ticket["learning"], ticket["observation"], result, state)
    except ValueError as exc:
        return _settings_error(result, f"{_safe_error(exc)} Nothing was saved.", "rejected")
    if not planned:
        return _settings_error(result, "Nothing to save. These settings already have the values you chose.", "rejected")

    http = _settings_transport(client)
    root = _session_root(client, result["session_id"])
    sent: set[str] = set()
    write_error = None
    try:
        learning_changes = [change for change in planned if change["kind"] == "learning"]
        if learning_changes:
            body = _session_configuration_patch(state["session_configuration"], learning_changes)
            sent.update(change["id"] for change in learning_changes)
            http.put(root, body={"configuration": body})
        by_peer: dict[str, list[dict[str, Any]]] = {}
        for change in planned:
            if change["kind"] == "observation":
                by_peer.setdefault(change["peer_id"], []).append(change)
        for peer_id, changes in by_peer.items():
            sent.update(change["id"] for change in changes)
            # Honcho merges the fields it is sent, so unchanged ones stay put.
            http.put(f"{root}/peers/{quote(peer_id, safe='')}/config", body={change["field"]: change["to"] == "on" for change in changes})
    except Exception as exc:
        # No retry. Later writes are skipped and the readback decides.
        write_error = _safe_error(exc)

    readback: dict[str, Any] = {"session_id": result["session_id"], "workspace_id": result["workspace_id"], "errors": [], "ok": True, "state": "connected"}
    _settings_base(readback, config)
    _load_settings(readback, config, client, current_session)
    failed_reads = {error["scope"] for error in readback["errors"]}
    readable = {
        "learning": not failed_reads & {"settings.transport", "settings.session"},
        "observation": not failed_reads & {"settings.transport", "settings.peers"},
    }
    for change in planned:
        readback_ok = readable[change["kind"]]
        stored = _stored_value(change, readback["learning"], readback["peers"]) if readback_ok else None
        if stored == change["to"]:
            status = "verified"
        elif not readback_ok:
            status = "unknown" if change["id"] in sent else "not_sent"
        else:
            status = "not_applied" if change["id"] in sent else "not_sent"
        result["changes"].append({**change, "status": status})
    for key in ("learning", "peers", "peers_truncated", "queue", "revision", "capabilities", "reasons", "server_version"):
        result[key] = readback[key]

    statuses = {change["status"] for change in result["changes"]}
    result["errors"] = [error for error in readback["errors"]]
    if write_error:
        result["errors"].insert(0, {"scope": "settings.save", "message": write_error})
    if statuses == {"verified"}:
        result.update(ok=True, verified=True, outcome="verified", state="verified")
    elif "unknown" in statuses:
        result.update(ok=False, outcome="unknown", state="outcome_unknown")
    elif "verified" in statuses:
        result.update(ok=False, outcome="partial", state="partial")
    else:
        result.update(ok=False, outcome="rejected", state="rejected")
    if result["outcome"] != "verified" and not result["errors"]:
        result["errors"].append({"scope": "settings.save", "message": "Honcho didn't return the new values."})
    return result


def _collect_snapshot(
    request: SnapshotRequest,
    *,
    config_factory: Callable[[], Any] | None = None,
    client_factory: Callable[[Any], Any] | None = None,
    session_metadata_loader: Callable[[str | None], dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Collect independently degradable metrics using Hermes's bound config."""

    started = time.monotonic()
    provider_version = None
    if config_factory is None or client_factory is None:
        honcho = _honcho_client_module()
        provider_version = _provider_version(honcho)
        config_factory = config_factory or cast(Callable[[], Any], honcho.HonchoClientConfig.from_global_config)
        client_factory = client_factory or cast(Callable[[Any], Any], honcho.get_honcho_client)

    config = config_factory()
    result = _base_snapshot(request, config, provider_version)
    active_profile = _clean(request.profile)
    focused_profile = _clean(request.focused_profile)
    active_connection = _clean(request.connection_id)
    focused_connection = _clean(request.focused_connection_id)
    if (
        active_profile
        and focused_profile
        and active_profile != focused_profile
    ) or (
        active_connection
        and focused_connection
        and active_connection != focused_connection
    ):
        result["state"] = "route_mismatch"
        result["errors"].append(
            {
                "scope": "routing",
                "message": "Focused chat belongs to a different Hermes profile or connection; Honcho reads were blocked.",
            }
        )
        result["latency_ms"] = round((time.monotonic() - started) * 1000)
        return result

    configured = result["config"]["configured"]
    if not configured:
        result["state"] = "not_configured"
        result["errors"].append(
            {
                "scope": "configuration",
                "message": "Honcho is not configured for this Hermes profile.",
            }
        )
        result["latency_ms"] = round((time.monotonic() - started) * 1000)
        return result
    if not getattr(config, "enabled", False):
        result["state"] = "disabled"
        result["errors"].append(
            {
                "scope": "configuration",
                "message": "Honcho is configured but disabled for this Hermes profile.",
            }
        )
        result["latency_ms"] = round((time.monotonic() - started) * 1000)
        return result

    try:
        client = client_factory(config)
    except Exception as exc:
        result["state"] = "unreachable"
        result["errors"].append({"scope": "connection", "message": _safe_error(exc)})
        result["latency_ms"] = round((time.monotonic() - started) * 1000)
        return result

    try:
        workspace_exists = _verify_existing_workspace(client, config.workspace_id)
    except Exception as exc:
        result["state"] = "unavailable"
        result["errors"].append(
            {"scope": "workspace", "message": _safe_error(exc)}
        )
        result["latency_ms"] = round((time.monotonic() - started) * 1000)
        return result
    if not workspace_exists:
        result["state"] = "workspace_missing"
        result["errors"].append(
            {
                "scope": "workspace",
                "message": "The configured Honcho workspace does not exist; read-only mode will not create it.",
            }
        )
        result["latency_ms"] = round((time.monotonic() - started) * 1000)
        return result

    successful_reads = 0

    def read(scope: str, operation: Callable[[], Any]) -> Any:
        nonlocal successful_reads
        try:
            value = operation()
            successful_reads += 1
            return value
        except Exception as exc:
            result["errors"].append({"scope": scope, "message": _safe_error(exc)})
            return None

    def total(key: str, operation: Callable[[], tuple[int, str]]) -> None:
        counted = read(key, operation)
        if counted is not None:
            result["totals"][key], result["total_kinds"][key] = counted

    # Decode inside each guarded read too. A malformed metric must not discard
    # all the independently successful reads.
    total("sessions", lambda: _sessions_total(client))
    total("peers", lambda: _page_total(client.peers(page=1, size=1)))
    result["queue"] = read("queue", lambda: _queue_payload(client.queue_status()))

    session_id = _clean(request.stored_session_id) or _clean(request.runtime_session_id)
    metadata_loader = session_metadata_loader or _load_hermes_session_metadata
    session_metadata = metadata_loader(session_id)
    cwd = _clean(session_metadata.get("cwd")) or _clean(request.cwd)
    title = _clean(session_metadata.get("title")) or _clean(request.session_title)
    title_source = _clean(session_metadata.get("title_source")) or _clean(
        request.session_title_source
    )
    gateway_key = _clean(request.gateway_session_key)
    try:
        # Local name resolution, not a Honcho read, so it is not counted as one.
        honcho_session_id = _resolve_session_name(
            config,
            cwd=cwd,
            title=title,
            title_source=title_source,
            session_id=session_id,
            gateway_key=gateway_key,
        )
    except Exception as exc:
        honcho_session_id = None
        result["errors"].append({"scope": "session_name", "message": _safe_error(exc)})
    result["chat"]["honcho_session_id"] = honcho_session_id
    result["chat"]["cwd"] = cwd
    result["chat"]["mapping_source"] = _mapping_source(
        config,
        cwd=cwd,
        title=title,
        title_source=title_source,
        session_id=session_id,
        gateway_key=gateway_key,
    )

    current_session = None
    if honcho_session_id:
        current_session = read(
            "current_session",
            lambda: _existing_session(client, honcho_session_id),
        )
        result["chat"]["found"] = current_session is not None

    if current_session is not None:
        def latest_messages() -> dict[str, Any]:
            page = current_session.messages(page=1, size=1, reverse=True)
            latest = page.items[0] if page.items else None
            count, kind = _page_total(page)
            return {
                "messages": count,
                "messages_kind": kind,
                "latest_message_at": _iso(latest.created_at) if latest else None,
                "latest_peer_id": latest.peer_id if latest else None,
            }

        messages = read("current_session.messages", latest_messages)
        if messages is not None:
            result["chat"].update(messages)

        session_peers = read("current_session.peers", lambda: {
            str(peer.id): peer for peer in current_session.peers()
        })
        if session_peers is not None:
            result["chat"]["peers"] = sorted(session_peers)

            observer_id, observed_id = _memory_relationship(config)
            observer = session_peers.get(observer_id) if observer_id and observed_id else None
            if observer is not None:
                total("conclusions", lambda: _page_total(
                    observer.conclusions_of(observed_id).list(page=1, size=1)
                ))

        result["chat"]["queue"] = read(
            "current_session.queue", lambda: _queue_payload(current_session.queue_status())
        )

    result["ok"] = successful_reads > 0
    result["state"] = ("partial" if result["errors"] else "connected") if result["ok"] else "unreachable"
    result["latency_ms"] = round((time.monotonic() - started) * 1000)
    return result


def _failure_payload(
    request: SnapshotRequest,
    *,
    state: str,
    scope: str,
    message: str,
    latency_ms: int,
) -> dict[str, Any]:
    return {
        "ok": False,
        "state": state,
        "version": PLUGIN_VERSION,
        "checked_at": dt.datetime.now(dt.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z"),
        "latency_ms": latency_ms,
        "profile": _clean(request.profile) or "default",
        "errors": [{"scope": scope, "message": message}],
    }


def _collect_in_profile(
    profile: str | None,
    request: SnapshotRequest,
    operation: Callable[[Any], dict[str, Any]],
) -> dict[str, Any]:
    """Bind Hermes's routed home and credentials for the worker's full lifetime.

    ctx.rest routes to a profile-owned backend or supplies ?profile= on a
    shared backend. The JSON body is UI provenance, never a scope selector.
    Enter in the worker so a timed-out/cancelled await cannot tear down a
    scope while the synchronous SDK call is still running.
    """
    from hermes_cli.plugins_cmd import _get_disabled_set, _get_enabled_set
    from hermes_cli.profiles import get_active_profile_name
    from hermes_cli.web_server_profiles import _config_profile_scope, _is_current_profile

    # An already scoped host may supply a home ContextVar rather than a query.
    # Passing None to Hermes's helper would retain that home but bind LAUNCH
    # credentials, so name the inherited home explicitly when it is a profile.
    if _is_current_profile(profile):
        bound_profile = get_active_profile_name()
        if bound_profile != "custom":
            profile = bound_profile
    with _config_profile_scope(profile):
        backend_profile = get_active_profile_name()
        if _is_route_mismatch(request) or any(
            label and label != backend_profile
            for label in (_clean(request.profile), _clean(request.focused_profile))
        ):
            raise HTTPException(409, "Focused chat does not match the routed Hermes profile or connection.")
        # Core's mount/runtime gates protect the process home. A shared remote
        # can route to another home, which must independently enable the plugin.
        if (
            "hermes-honcho-plugin" not in _get_enabled_set()
            or "hermes-honcho-plugin" in _get_disabled_set()
        ):
            raise HTTPException(404, "Plugin not found")
        return operation(request.model_copy(update={"profile": backend_profile}))


async def _run_collector(
    request: SnapshotRequest,
    collector: Callable[[Any], dict[str, Any]],
    profile: str | None = None,
    *, timeout: float | None = None,
) -> dict[str, Any]:
    timeout = REQUEST_TIMEOUT_SECONDS if timeout is None else timeout
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_collect_in_profile, profile, request, collector),
            timeout=timeout,
        )
    except HTTPException:
        raise
    except asyncio.TimeoutError:
        return _failure_payload(
            request,
            state="unreachable",
            scope="connection",
            message="Honcho did not respond before the request timed out.",
            latency_ms=int(timeout * 1000),
        )
    except Exception as exc:
        return _failure_payload(
            request,
            state="error",
            scope="plugin",
            message=_safe_error(exc),
            latency_ms=0,
        )


@router.post("/snapshot")
async def snapshot(request: SnapshotRequest, profile: str | None = None) -> dict[str, Any]:
    """Return a safe point-in-time view for the currently focused desktop chat."""

    return await _run_collector(request, _collect_snapshot, profile)


@router.post("/messages")
async def messages(request: MessagesRequest, profile: str | None = None) -> dict[str, Any]:
    """Return one newest-first page of messages for the resolved focused session."""

    return await _run_collector(request, _collect_messages, profile)


@router.post("/conclusions")
async def conclusions(request: ConclusionsRequest, profile: str | None = None) -> dict[str, Any]:
    """Return observer-to-user conclusions with explicit source provenance."""

    return await _run_collector(request, _collect_conclusions, profile)


@router.post("/context")
async def context(request: ContextRequest, profile: str | None = None) -> dict[str, Any]:
    """Return a bounded inspector view of the focused session's recall layers."""

    return await _run_collector(request, _collect_context, profile)


@router.post("/search")
async def search(request: SearchRequest, profile: str | None = None) -> dict[str, Any]:
    """Run an explicitly triggered Honcho-native scoped message search."""

    return await _run_collector(request, _collect_search, profile)


@router.post("/scopes")
async def scopes(request: ScopesRequest, profile: str | None = None) -> dict[str, Any]:
    """Return a bounded page of existing Honcho visibility scopes."""

    return await _run_collector(request, _collect_scopes, profile)


@router.post("/capabilities")
async def capabilities(request: SnapshotRequest, profile: str | None = None) -> dict:
    return await _run_collector(request, _collect_capabilities, profile)


@router.post("/ask")
async def ask(request: AskRequest, profile: str | None = None) -> dict:
    return await _run_collector(request, _collect_ask, profile, timeout=90)


@router.post("/correction-ticket")
async def correction_ticket(request: CorrectionTicketRequest, profile: str | None = None) -> dict:
    return await _run_collector(request, _collect_correction_ticket, profile)


@router.post("/corrections")
async def corrections(request: CorrectionRequest, profile: str | None = None) -> dict:
    result = await _run_collector(request, _collect_correction, profile)
    if "outcome" not in result:
        result.update(verified=False, outcome="unknown", item=None)
    return result


@router.post("/conclusion-detail")
async def conclusion_detail(request: ConclusionDetailRequest, profile: str | None = None) -> dict:
    return await _run_collector(request, _collect_conclusion_detail, profile)


@router.post("/conclusion-search")
async def conclusion_search(request: ConclusionSearchRequest, profile: str | None = None) -> dict:
    return await _run_collector(request, _collect_conclusion_search, profile)


@router.post("/instructions")
async def instructions(request: InstructionsRequest, profile: str | None = None) -> dict[str, Any]:
    """Return the custom instructions Honcho 3.3+ applies to the focused session."""

    return await _run_collector(request, _collect_instructions, profile)


@router.post("/session-settings")
async def session_settings(request: SessionSettingsRequest, profile: str | None = None) -> dict[str, Any]:
    """Return what Honcho learns from new messages in the focused session."""

    return await _run_collector(request, _collect_session_settings, profile)


@router.post("/session-settings-ticket")
async def session_settings_ticket(request: SessionSettingsTicketRequest, profile: str | None = None) -> dict[str, Any]:
    """Validate reviewed changes against the current values. Writes nothing."""

    return await _run_collector(request, _collect_session_settings_ticket, profile)


@router.post("/session-settings-save")
async def session_settings_save(request: SessionSettingsSaveRequest, profile: str | None = None) -> dict[str, Any]:
    """Consume one confirmed ticket, write it once, and read every value back."""

    result = await _run_collector(request, _collect_session_settings_save, profile, timeout=40)
    if "outcome" not in result:
        # Timed out or failed inside the worker: a write may have landed.
        result.update(verified=False, outcome="unknown", changes=[])
    return result


@router.post("/activity")
async def activity(request: ActivityRequest, profile: str | None = None) -> dict[str, Any]:
    """Return aggregate reasoning activity exposed by the installed SDK."""

    return await _run_collector(request, _collect_activity, profile)


@router.post("/upload-ticket")
async def upload_ticket(request: UploadTicketRequest, profile: str | None = None) -> dict[str, Any]:
    """Validate and bind a one-time upload to the existing focused session."""

    return await _run_collector(request, _collect_upload_ticket, profile)


@router.post("/uploads/{ticket}")
async def upload(
    ticket: str, file: UploadFile = File(...), profile: str | None = None,
) -> dict[str, Any]:
    """Consume one confirmed ticket and upload a single file to Honcho."""

    payload = _take_upload_ticket(ticket)
    if payload is None:
        await file.close()
        return {
            "ok": False,
            "state": "ticket_expired",
            "committed": False,
            "created_count": 0,
            "created": [],
            "errors": [
                {
                    "scope": "upload.ticket",
                    "message": "The upload confirmation expired or was already used.",
                }
            ],
        }

    request = UploadTicketRequest.model_validate(payload["request"])
    filename = str(file.filename or "file")
    content_type = str(file.content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    try:
        content = await file.read(request.size + 1)
        if len(content) != request.size:
            result = _failure_payload(
                request, state="ticket_mismatch", scope="upload.ticket",
                message="The uploaded file size does not match the confirmed selection.", latency_ms=0,
            )
            result.update({"committed": False, "created_count": 0, "created": []})
            return result
        return await asyncio.wait_for(
            asyncio.to_thread(
                _collect_in_profile,
                profile,
                request,
                lambda _: _collect_upload(
                    payload,
                    filename=filename,
                    content_type=content_type,
                    content=content,
                ),
            ),
            timeout=UPLOAD_TIMEOUT_SECONDS,
        )
    except HTTPException:
        raise
    except asyncio.TimeoutError:
        result = _failure_payload(
            request,
            state="outcome_unknown",
            scope="upload",
            message="Honcho did not confirm the upload before the timeout; do not retry without checking Messages.",
            latency_ms=UPLOAD_TIMEOUT_SECONDS * 1000,
        )
        result.update({"committed": None, "created_count": 0, "created": []})
        return result
    except Exception as exc:
        result = _failure_payload(
            request,
            state="upload_failed",
            scope="upload",
            message=_safe_error(exc),
            latency_ms=0,
        )
        result.update({"committed": False, "created_count": 0, "created": []})
        return result
    finally:
        await file.close()
