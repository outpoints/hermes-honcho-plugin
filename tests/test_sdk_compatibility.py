"""Offline contract tests using the real installed SDK and synthetic v3 API data.

Run with SDK 2.2, 2.4 and 2.5 on PYTHONPATH. Only the HTTP boundary is mocked.
No personal Honcho configuration, credentials, or network services are used.
"""
from __future__ import annotations

import inspect
import json
import unittest
import warnings
from types import SimpleNamespace

import httpx
from pydantic import ValidationError
from honcho import Honcho
from honcho import api_types
from honcho.conclusions import Conclusion
from honcho.session import Session

from test_plugin_api import plugin_api


STAMP = "2026-01-01T00:00:00Z"
WORKSPACE = "fixture-workspace"
SESSION = "fixture-session"
ROOT = f"/v3/workspaces/{WORKSPACE}"
SESSION_ROOT = f"{ROOT}/sessions/{SESSION}"


class SDKCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.failures = {}
        self.workspace_exists = True
        self.session_exists = True
        self.upload_enabled = False
        # Honcho 3.4 adds a required `uid` to workspace, session and peer
        # records. Older servers omit it.
        self.server_version = "3.4.1"
        self.include_uid = True
        self.workspace_config = {}
        self.session_config = {}
        # Fields newer servers add to records and pages (Honcho 3.5 to 3.8).
        self.workspace_extras = {}
        self.session_extras = {}
        self.page_extras = {}
        self.conclusion_page_total = None
        # Whose view of the user the provider reads: the AI peer's (provider
        # 1.2.0 and older) or the user's own (1.3.0 and newer).
        self.observer = "agent"
        self.cited_messages = {}
        self.openapi_schemas = None
        self.scope_extras = {}
        self.summaries = {"short_summary": None, "long_summary": None}
        self.message = {
            "id": "message-fixture", "content": "Synthetic fixture content.",
            "peer_id": "human", "session_id": SESSION, "workspace_id": WORKSPACE,
            "metadata": {}, "created_at": STAMP, "token_count": 5,
        }
        self.conclusion = {
            "id": "conclusion-fixture", "content": "Synthetic derived fact.",
            "observer_id": "agent", "observed_id": "human", "session_id": SESSION,
            "level": "deductive", "source_ids": ["premise-fixture"],
            "times_derived": 4, "created_at": STAMP,
        }
        self.config = SimpleNamespace(
            api_key=None, base_url="http://honcho.invalid", environment="local",
            enabled=True, host="fixture", workspace_id=WORKSPACE,
            session_strategy="per-session", recall_mode="hybrid", save_messages=True,
            write_frequency="async", peer_name="human", ai_peer="agent",
            sessions={}, resolve_session_name=lambda **_: SESSION,
        )
        self.http = httpx.Client(transport=httpx.MockTransport(self.handle))
        self.addCleanup(self.http.close)
        self.client = Honcho(
            base_url="http://honcho.invalid", environment="local", api_key="fixture-only",
            workspace_id=WORKSPACE, http_client=self.http, max_retries=0,
        )

    def handle(self, request):
        path = request.url.path
        body = json.loads(request.content) if request.headers.get("content-type", "").startswith("application/json") and request.content else None
        self.calls.append((request.method, path, dict(request.url.params), body))
        if path in self.failures:
            if isinstance(self.failures[path], Exception):
                raise self.failures[path]
            return httpx.Response(self.failures[path], json={"message": "Synthetic service failure"})

        def response(value):
            return httpx.Response(200, json=value)

        def page(items, total=None):
            return response({"items": items, "total": len(items) if total is None else total, "page": int(request.url.params.get("page", 1)), "size": int(request.url.params.get("size", 25)), "pages": 1 if items else 0, **self.page_extras})

        if (request.method, path) == ("POST", "/v3/workspaces/list"):
            self.assertEqual(body, {"filters": {"id": WORKSPACE}})
            return page([self.record({"id": WORKSPACE, "created_at": STAMP, "metadata": {}, "configuration": self.workspace_config, **self.workspace_extras})] if self.workspace_exists else [])
        if (request.method, path) == ("POST", f"{ROOT}/sessions/list"):
            if body and body.get("filters"):
                self.assertEqual(body["filters"], {"id": SESSION})
            return page([self.record({"id": SESSION, "workspace_id": WORKSPACE, "is_active": True, "created_at": STAMP, "metadata": {}, "configuration": self.session_config, **self.session_extras})] if self.session_exists else [])
        if (request.method, path) == ("GET", "/openapi.json"):
            return response({"openapi": "3.1.0", "info": {"title": "Honcho API", "version": self.server_version}, **({"components": {"schemas": self.openapi_schemas}} if self.openapi_schemas else {})})
        if (request.method, path) == ("GET", f"{SESSION_ROOT}/summaries"):
            return response({"id": SESSION, **self.summaries})
        peers = [self.record({"id": name, "workspace_id": WORKSPACE, "created_at": STAMP}) for name in ("human", "agent")]
        if (request.method, path) == ("POST", f"{ROOT}/peers/list") or (request.method, path) == ("GET", f"{SESSION_ROOT}/peers"):
            return page(peers)
        if (request.method, path) == ("POST", f"{SESSION_ROOT}/messages/list"):
            self.assertEqual(request.url.params.get("reverse"), "true")
            return page([self.message])
        if (request.method, path) == ("GET", f"{ROOT}/queue/status"):
            return response({"total_work_units": 9, "completed_work_units": 5, "in_progress_work_units": 1, "pending_work_units": 3})
        if (request.method, path) == ("POST", f"{ROOT}/conclusions/list"):
            self.assertEqual(body["filters"]["observer_id"], self.observer)
            self.assertEqual(body["filters"]["observed_id"], "human")
            # Honcho's default is newest first. reverse=true would show the oldest.
            self.assertNotEqual(request.url.params.get("reverse"), "true")
            return page([self.conclusion], self.conclusion_page_total)
        if (request.method, path) == ("GET", f"{SESSION_ROOT}/context"):
            self.assertEqual(request.url.params["peer_target"], "human")
            if self.observer == "human":
                # The user's own view: no perspective, as Honcho reads it.
                self.assertNotIn("peer_perspective", request.url.params)
            else:
                self.assertEqual(request.url.params["peer_perspective"], self.observer)
            self.assertEqual(request.url.params["tokens"], "2048")
            if "limit_to_session" in inspect.signature(Session.context).parameters:
                self.assertEqual(request.url.params["limit_to_session"], "true")
            return response({
                "id": SESSION, "messages": [self.message],
                "summary": {"content": "Synthetic summary.", "message_id": self.message["id"], "summary_type": "short", "created_at": STAMP, "token_count": 3},
                "peer_representation": "Synthetic session context.", "peer_card": None,
            })
        if (request.method, path) == ("GET", f"{ROOT}/peers/{self.observer}/context"):
            return response({"peer_id": self.observer, "target_id": "human", "representation": "Synthetic workspace context.", "peer_card": None})
        if request.method == "GET" and path.startswith(f"{SESSION_ROOT}/messages/") and path.rsplit("/", 1)[1] in self.cited_messages:
            return response(self.cited_messages[path.rsplit("/", 1)[1]])
        if (request.method, path) == ("POST", f"{ROOT}/peers/{self.observer}/representation"):
            self.assertEqual(body["session_id"], SESSION)
            self.assertEqual(body["target"], "human")
            return response({"representation": "Synthetic scoped representation."})
        if (request.method, path) == ("GET", f"{ROOT}/peers/human/card"):
            return response({"peer_card": None})
        if request.method == "POST" and path in (f"{SESSION_ROOT}/search", f"{ROOT}/peers/human/search", f"{ROOT}/search"):
            self.assertEqual(body["query"], "fixture")
            self.assertEqual(body["limit"], 7)
            return response([self.message])
        if (request.method, path) == ("POST", f"{ROOT}/scopes/list"):
            return page([{"id": "engineering", "metadata": {}, "created_at": STAMP, **self.scope_extras}])
        if (request.method, path) == ("GET", f"{ROOT}/scopes/engineering"):
            return response({"id": "engineering", "metadata": {}, "created_at": STAMP})
        if self.upload_enabled and (request.method, path) == ("POST", f"{SESSION_ROOT}/messages/upload"):
            self.assertIn(b"fixture upload", request.content)
            self.assertIn(b"human", request.content)
            return response([self.message, {**self.message, "id": "message-second"}])
        if self.upload_enabled and request.method == "GET" and path in (f"{SESSION_ROOT}/messages/message-fixture", f"{SESSION_ROOT}/messages/message-second"):
            return response({**self.message, "id": path.rsplit("/", 1)[1]})
        self.fail(f"Unexpected request, possibly a get-or-create write: {request.method} {path}")

    def record(self, item):
        return {**item, "uid": f"uid-{item['id']}"} if self.include_uid else item

    def collect(self, name, **kwargs):
        request_class = getattr(plugin_api, f"{name.title()}Request")
        return getattr(plugin_api, f"_collect_{name}")(
            request_class(stored_session_id="fixture-hermes", **kwargs),
            config_factory=lambda: self.config, client_factory=lambda _: self.client,
            session_metadata_loader=lambda _: {},
        )

    def test_summary_messages_queues_and_conclusions_use_real_sdk(self):
        snapshot = self.collect("snapshot")
        self.assertEqual(snapshot["errors"], [])
        self.assertEqual(snapshot["chat"]["messages"], 1)
        self.assertEqual(snapshot["totals"], {"sessions": 1, "peers": 2, "conclusions": 1})
        messages = self.collect("messages", page=2)
        self.assertEqual(messages["items"][0]["content"], self.message["content"])
        self.assertEqual(messages["page"], 2)
        activity = self.collect("activity")
        self.assertEqual(activity["workspace_queue"]["pending"], 3)
        self.assertEqual(activity["session_queue"]["total"], 9)
        self.assertIsNone(activity["failed"])
        conclusions = self.collect("conclusions")
        self.assertEqual(conclusions["errors"], [])
        item = conclusions["items"][0]
        self.assertEqual(item["content"], self.conclusion["content"])
        if "source_ids" in inspect.signature(Conclusion).parameters:
            self.assertEqual(item["source_ids"], ["premise-fixture"])
            self.assertEqual(item["times_derived"], 4)
        else:
            self.assertIsNone(item["source_ids"])
            self.assertIsNone(item["times_derived"])
        filters = [call[3]["filters"] for call in self.calls if call[1].endswith("/conclusions/list")]
        self.assertEqual(filters[-1]["session_id"], SESSION)

    def test_context_reads_models_without_deprecated_card_api(self):
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            result = self.collect("context")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["session"]["summary"], "Synthetic summary.")
        self.assertEqual(result["session"]["representation"], "Synthetic session context.")
        self.assertEqual(result["peer_context"], "Synthetic workspace context.")
        self.assertEqual(result["session"]["messages"][0]["session_id"], SESSION)
        self.assertIsNone(result["session"]["token_count"])
        self.assertEqual(result["peer_card"], [])
        self.assertEqual(result["stored_summaries"], {"short": None, "long": None})

    def test_stored_summaries_are_read_without_the_budget(self):
        summary = {"content": "Synthetic long summary.", "message_id": "message-fixture", "summary_type": "long", "created_at": STAMP, "token_count": 6000}
        self.summaries = {"short_summary": {**summary, "content": "Synthetic short summary.", "summary_type": "short", "token_count": 1500}, "long_summary": summary}
        result = self.collect("context")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["stored_summaries"]["long"]["content"], "Synthetic long summary.")
        self.assertEqual(result["stored_summaries"]["long"]["token_count"], 6000)
        self.assertEqual(result["stored_summaries"]["short"]["token_count"], 1500)

    # Honcho 3.3 configurations: the shared text, per-agent text, a dialectic
    # section, and explicit "" values. honcho-ai 2.5.1 and older reject the
    # nested summary/dream/peer_card keys inside their response models.
    WORKSPACE_33 = {
        "custom_instructions": "Workspace shared.",
        "summary": {"enabled": True, "custom_instructions": "Workspace summary."},
        "peer_card": {"use": True, "custom_instructions": "Workspace card."},
        "dialectic": {"custom_instructions": "Workspace answers."},
    }
    SESSION_33 = {
        "dream": {"enabled": True, "custom_instructions": "Session dream."},
        "dialectic": {"custom_instructions": ""},
    }

    def test_reads_survive_honcho_33_instruction_configuration(self):
        self.workspace_config, self.session_config = self.WORKSPACE_33, self.SESSION_33
        if not hasattr(api_types, "DialecticConfiguration"):
            # Prove this SDK really rejects the payload, so the fallback runs.
            # A throwaway client marked verified, as the plugin's preflight
            # does, so the SDK skips its get-or-create workspace call.
            probe = Honcho(base_url="http://honcho.invalid", environment="local", api_key="fixture-only", workspace_id=WORKSPACE, http_client=self.http, max_retries=0)
            probe._workspace_ensured = True
            with self.assertRaises(ValidationError):
                probe.sessions(filters={"id": SESSION}, page=1, size=1)
            with self.assertRaises(ValidationError):
                probe.workspaces(filters={"id": WORKSPACE}, page=1, size=1)
            self.calls.clear()
        snapshot = self.collect("snapshot")
        self.assertEqual(snapshot["errors"], [])
        self.assertEqual(snapshot["state"], "connected")
        self.assertTrue(snapshot["chat"]["found"])
        self.assertEqual(snapshot["totals"]["sessions"], 1)
        for name, kwargs in (("messages", {}), ("conclusions", {}), ("context", {}), ("activity", {}), ("search", {"scope": "session", "query": "fixture", "limit": 7})):
            with self.subTest(collector=name):
                result = self.collect(name, **kwargs)
                self.assertEqual(result["errors"], [])
                self.assertTrue(result["ok"])
        # The handler fails on any unexpected request, including get-or-create.
        self.assertFalse(any(method == "POST" and path in (f"{ROOT}/sessions", "/v3/workspaces") for method, path, *_ in self.calls))

    def collect_instructions(self):
        return plugin_api._collect_instructions(
            plugin_api.InstructionsRequest(stored_session_id="fixture-hermes"),
            config_factory=lambda: self.config, client_factory=lambda _: self.client,
            session_metadata_loader=lambda _: {},
        )

    def test_instructions_resolve_like_honcho_33(self):
        self.workspace_config, self.session_config = self.WORKSPACE_33, self.SESSION_33
        result = self.collect_instructions()
        self.assertEqual(result["errors"], [])
        self.assertTrue(result["capabilities"]["instructions"])
        self.assertEqual(result["server_version"], self.server_version)
        self.assertTrue(result["configured"])
        self.assertEqual(result["shared"], {"text": "Workspace shared.", "text_truncated": False, "source": "workspace.shared", "off": False})
        resolved = {entry["module"]: (entry["source"], entry["text"], entry["off"]) for entry in result["agents"]}
        self.assertEqual(resolved, {
            "reasoning": ("workspace.shared", "Workspace shared.", False),
            "summary": ("workspace.summary", "Workspace summary.", False),
            "dialectic": ("session.dialectic", None, True),
            "dream": ("session.dream", "Session dream.", False),
            "peer_card": ("workspace.peer_card", "Workspace card.", False),
        })
        # Questions across sessions have no session level.
        self.assertEqual((result["across_sessions"]["source"], result["across_sessions"]["text"]), ("workspace.dialectic", "Workspace answers."))

    def test_unconfigured_33_workspace_reports_none_set(self):
        result = self.collect_instructions()
        self.assertTrue(result["capabilities"]["instructions"])
        self.assertFalse(result["configured"])
        self.assertTrue(all(entry["source"] is None for entry in result["agents"]))
        self.assertIsNone(result["shared"]["source"])

    def test_instructions_stay_hidden_on_older_or_unverified_servers(self):
        for version, failure, reason in (("3.2.2", None, "3.3.0 or later"), ("development", None, "Couldn't confirm"), ("3.3.0", 503, "Couldn't confirm")):
            with self.subTest(version=version, failure=failure):
                self.calls.clear()
                self.server_version = version
                self.failures = {"/openapi.json": failure} if failure else {}
                result = self.collect_instructions()
                self.assertFalse(result["capabilities"]["instructions"])
                self.assertIn(reason, result["reason"])
                self.assertEqual(result["agents"], [])
                self.assertFalse(result["configured"])
                # Only the preflight's workspace and session checks were read.
                self.assertEqual(sum(path.endswith("/list") for _, path, *_ in self.calls), 2)

    def test_instructions_fail_closed_when_a_level_is_malformed_or_missing(self):
        self.session_config = "not a configuration"
        result = self.collect_instructions()
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "unavailable")
        self.assertEqual(result["agents"], [])
        self.assertEqual([error["scope"] for error in result["errors"]], ["instructions.session"])
        self.session_config = {}
        self.session_exists = False
        result = self.collect_instructions()
        self.assertEqual(result["state"], "session_missing")
        self.assertFalse(result["capabilities"]["instructions"])

    def test_every_read_accepts_both_34_and_older_record_shapes(self):
        self.workspace_config, self.session_config = self.WORKSPACE_33, self.SESSION_33
        for include_uid, version in ((True, "3.4.1"), (False, "3.3.0")):
            with self.subTest(uid=include_uid, server=version):
                self.include_uid, self.server_version = include_uid, version
                self.calls.clear()
                for name, kwargs in (("snapshot", {}), ("messages", {}), ("conclusions", {}), ("context", {}), ("activity", {}), ("search", {"scope": "session", "query": "fixture", "limit": 7})):
                    result = self.collect(name, **kwargs)
                    self.assertEqual(result["errors"], [], name)
                    self.assertTrue(result["ok"], name)
                instructions = self.collect_instructions()
                self.assertEqual(instructions["errors"], [])
                self.assertTrue(instructions["capabilities"]["instructions"])
                self.assertEqual(instructions["server_version"], version)
                self.assertTrue(instructions["configured"])

    def test_search_preserves_selected_boundary(self):
        for scope, path in (("session", f"{SESSION_ROOT}/search"), ("peer", f"{ROOT}/peers/human/search"), ("workspace", f"{ROOT}/search")):
            with self.subTest(scope=scope):
                result = self.collect("search", scope=scope, query="fixture", limit=7)
                self.assertEqual(result["errors"], [])
                self.assertEqual(result["items"][0]["rank"], 1)
                self.assertEqual(self.calls[-1][1], path)

    def test_scopes_are_gated_and_lookup_never_creates(self):
        listing = self.collect("scopes")
        if not hasattr(Honcho, "scopes"):
            self.assertEqual(listing["state"], "unsupported_sdk")
            self.assertFalse(listing["capabilities"]["scope_search"])
            return
        self.assertEqual(listing["errors"], [])
        self.assertEqual(listing["items"][0]["id"], "engineering")
        self.calls.clear()
        result = self.collect("search", scope="honcho", scope_id="engineering", query="fixture", limit=7)
        self.assertEqual(result["errors"], [])
        self.assertEqual(self.calls[-1][3]["scope"], "engineering")
        if hasattr(Honcho, "get_scope"):
            self.assertIn(("GET", f"{ROOT}/scopes/engineering"), [(call[0], call[1]) for call in self.calls])

    def test_missing_workspace_or_session_does_not_provision(self):
        self.workspace_exists = False
        self.assertEqual(self.collect("messages")["state"], "workspace_missing")
        self.assertEqual(len(self.calls), 1)
        self.workspace_exists = True
        self.session_exists = False
        self.assertEqual(self.collect("messages")["state"], "session_missing")
        self.assertFalse(any(call[1].endswith("/messages/list") for call in self.calls))

    def test_scope_failures_do_not_enable_controls_or_broaden_search(self):
        if not hasattr(Honcho, "scopes"):
            self.assertEqual(self.collect("scopes")["state"], "unsupported_sdk")
            return
        self.failures[f"{ROOT}/scopes/list"] = 403
        result = self.collect("scopes")
        self.assertFalse(result["ok"])
        self.assertFalse(result["capabilities"]["scope_listing"])
        self.assertFalse(result["capabilities"]["scope_search"])
        if hasattr(Honcho, "get_scope"):
            for status, state in ((404, "scope_missing"), (403, "unavailable"), (503, "unavailable")):
                with self.subTest(status=status):
                    self.calls.clear()
                    self.failures[f"{ROOT}/scopes/engineering"] = status
                    result = self.collect("search", scope="honcho", scope_id="engineering", query="fixture", limit=7)
                    self.assertEqual(result["state"], state)
                    self.assertFalse(any(call[1].endswith("/search") for call in self.calls))

    def test_provider_503_preserves_unrelated_layers(self):
        self.failures[f"{ROOT}/peers/agent/context"] = 503
        result = self.collect("context")
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"], "partial")
        self.assertEqual(result["session"]["summary"], "Synthetic summary.")
        self.assertIsNone(result["peer_context"])
        self.assertTrue(any(error["scope"] == "context.peer" for error in result["errors"]))

    def test_confirmed_upload_reads_back_every_created_message(self):
        tickets = []
        request = plugin_api.UploadTicketRequest(stored_session_id="fixture-hermes", filename="fixture.txt", content_type="text/plain", size=len(b"fixture upload"), source_kind="file")
        deps = dict(config_factory=lambda: self.config, client_factory=lambda _: self.client, session_metadata_loader=lambda _: {})
        prepared = plugin_api._collect_upload_ticket(request, **deps, ticket_store=lambda ticket: (tickets.append(ticket), "fixture-ticket")[1])
        self.assertEqual(prepared["state"], "ready")
        self.assertFalse(any(call[1].endswith("/upload") for call in self.calls))
        self.upload_enabled = True
        result = plugin_api._collect_upload(tickets[0], filename="fixture.txt", content_type="text/plain", content=b"fixture upload", **deps)
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["state"], "verified")
        self.assertEqual(result["created_count"], 2)
        self.assertEqual([item["id"] for item in result["created"]], ["message-fixture", "message-second"])
        self.assertEqual([call[1] for call in self.calls[-2:]], [f"{SESSION_ROOT}/messages/message-fixture", f"{SESSION_ROOT}/messages/message-second"])

    # ── Honcho 3.5 to 3.8 ──────────────────────────────────────────────────

    def use_honcho_38_shapes(self):
        """Fields Honcho 3.5 to 3.8 add to records and pages."""
        self.server_version = "3.8.0"
        # 3.8 `organizer` (experimental) beside 3.3 instruction sections.
        self.workspace_config = {**self.WORKSPACE_33, "organizer": {"model_enabled": False, "apply": False}}
        self.session_config = self.SESSION_33
        self.workspace_extras = {"auto": False}  # 3.7
        self.session_extras = {"scopes": ["hermes-honcho-plugin", "fixture-host"]}  # 3.5 include_scopes
        self.scope_extras = {"session_count": 3}  # 3.5 include_session_count
        self.page_extras = {"total_kind": "exact", "next_cursor": None}  # 3.8
        self.conclusion = {**self.conclusion, "source_message_ids": None}  # 3.5

    def test_every_read_accepts_honcho_35_to_38_record_shapes(self):
        self.use_honcho_38_shapes()
        for name, kwargs in (("snapshot", {}), ("messages", {}), ("conclusions", {}), ("context", {}), ("activity", {}), ("scopes", {}), ("search", {"scope": "session", "query": "fixture", "limit": 7})):
            with self.subTest(collector=name):
                if name == "scopes" and not hasattr(Honcho, "scopes"):
                    continue
                result = self.collect(name, **kwargs)
                self.assertEqual(result["errors"], [], name)
                self.assertTrue(result["ok"], name)
        instructions = self.collect_instructions()
        self.assertEqual(instructions["errors"], [])
        self.assertTrue(instructions["configured"])
        self.assertFalse(any(method == "POST" and path in (f"{ROOT}/sessions", "/v3/workspaces") for method, path, *_ in self.calls))

    def test_list_totals_say_how_to_read_them(self):
        cases = (
            ({"total_kind": "estimate"}, 950_040, "estimate"),  # 3.8 background count
            ({"total_kind": "at_least"}, 151, "at_least"),      # 3.8 later page
            ({"total_kind": "at_most"}, 40, "at_most"),
            ({}, 100_001, "at_least"),                          # 3.6/3.7 cap, no kind
            ({}, 14, "exact"),                                  # before 3.8
            ({"total_kind": "invented"}, 14, "exact"),
        )
        for extras, total, kind in cases:
            with self.subTest(extras=extras, total=total):
                self.page_extras, self.conclusion_page_total = extras, total
                listing = self.collect("conclusions")
                self.assertEqual((listing["total"], listing["total_kind"]), (total, kind))
                snapshot = self.collect("snapshot")
                self.assertEqual((snapshot["totals"]["conclusions"], snapshot["total_kinds"]["conclusions"]), (total, kind))
        self.page_extras = {"total_kind": "estimate"}
        self.assertEqual(self.collect("messages")["total_kind"], "estimate")
        self.assertEqual(self.collect("snapshot")["chat"]["messages_kind"], "estimate")

    def test_search_time_limit_is_explained_and_never_repeated(self):
        # The SDK's default policy retries 5xx. Honcho 3.7 answers 504 when a
        # search runs past DB_SEARCH_STATEMENT_TIMEOUT_MS.
        self.client = Honcho(
            base_url="http://honcho.invalid", environment="local", api_key="fixture-only",
            workspace_id=WORKSPACE, http_client=self.http,
        )
        self.assertGreater(self.client._http.max_retries, 0)
        for path, scope in ((f"{SESSION_ROOT}/search", "session"), (f"{ROOT}/search", "workspace")):
            with self.subTest(scope=scope):
                self.calls.clear()
                self.failures = {path: 504}
                result = self.collect("search", scope=scope, query="fixture", limit=7)
                self.assertEqual(result["state"], "unavailable")
                self.assertIn("time limit", result["errors"][0]["message"])
                self.assertEqual(sum(call[1] == path for call in self.calls), 1)
        # Hermes's cached client keeps its own policy.
        self.assertGreater(self.client._http.max_retries, 0)

    def use_per_chat_provider(self):
        """hermes-plugin-honcho 1.3.0's config: no session strategy, and a
        resolver that accepts only the session id."""
        resolved = []

        def resolve_session_name(session_id=None):
            resolved.append(session_id)
            return SESSION if session_id else None

        self.config = SimpleNamespace(
            api_key=None, base_url="http://honcho.invalid", environment="production",
            enabled=True, host="hermes", workspace_id=WORKSPACE, timeout=None,
            peer_name="human", ai_peer="agent", pin_peer_name=False, user_peer_aliases={},
            runtime_peer_prefix="", a2a_sessions=True, auto_recall=True,
            dialectic_reasoning_level="medium", dialectic_cadence=2, raw={},
            explicitly_configured=True, resolve_session_name=resolve_session_name,
        )
        self.observer = "human"
        return resolved

    def test_per_chat_provider_reads_the_users_own_view(self):
        resolved = self.use_per_chat_provider()
        snapshot = self.collect("snapshot")
        self.assertEqual(snapshot["errors"], [])
        self.assertEqual(snapshot["state"], "connected")
        self.assertEqual(snapshot["chat"]["honcho_session_id"], SESSION)
        self.assertEqual(snapshot["chat"]["mapping_source"], "Hermes session")
        self.assertEqual(resolved, ["fixture-hermes"])
        config = snapshot["config"]
        self.assertEqual(
            {key: config[key] for key in ("session_mapping", "session_strategy", "recall_mode", "write_frequency", "save_messages", "auto_recall", "recall_level", "recall_cadence", "memory_observer", "memory_observed", "memory_view")},
            {"session_mapping": "per-chat", "session_strategy": None, "recall_mode": None, "write_frequency": None, "save_messages": None, "auto_recall": True, "recall_level": "medium", "recall_cadence": 2, "memory_observer": "human", "memory_observed": "human", "memory_view": "self"},
        )
        self.assertEqual(snapshot["totals"]["conclusions"], 1)
        for name, kwargs in (("messages", {}), ("conclusions", {}), ("context", {}), ("activity", {}), ("search", {"scope": "peer", "query": "fixture", "limit": 7})):
            with self.subTest(collector=name):
                result = self.collect(name, **kwargs)
                self.assertEqual(result["errors"], [], name)
                self.assertTrue(result["ok"], name)
        self.assertEqual(self.collect("conclusions")["observer_id"], "human")
        self.assertEqual(self.collect("context")["observer_peer_id"], "human")

    def test_per_chat_provider_has_no_session_for_a_draft(self):
        resolved = self.use_per_chat_provider()
        result = plugin_api._collect_snapshot(
            plugin_api.SnapshotRequest(cwd="/fixture/project"),
            config_factory=lambda: self.config, client_factory=lambda _: self.client,
            session_metadata_loader=lambda _: {},
        )
        self.assertIsNone(result["chat"]["honcho_session_id"])
        self.assertIsNone(result["chat"]["mapping_source"])
        self.assertEqual(resolved, [])
        messages = plugin_api._collect_messages(
            plugin_api.MessagesRequest(cwd="/fixture/project"),
            config_factory=lambda: self.config, client_factory=lambda _: self.client,
            session_metadata_loader=lambda _: {},
        )
        self.assertEqual(messages["state"], "session_unresolved")
        self.assertEqual(resolved, [])

    def explicit_conclusion_with_citations(self):
        cited = [{**self.message, "id": f"cited-{index}"} for index in range(2)]
        self.cited_messages = {item["id"]: item for item in cited}
        self.conclusion = {**self.conclusion, "level": "explicit", "source_ids": None, "source_message_ids": [item["id"] for item in cited]}
        return cited

    def collect_detail(self):
        return plugin_api._collect_conclusion_detail(
            plugin_api.ConclusionDetailRequest(stored_session_id="fixture-hermes", conclusion_id="conclusion-fixture"),
            config_factory=lambda: self.config, client_factory=lambda _: self.client,
            session_metadata_loader=lambda _: {},
        )

    def test_cited_messages_are_read_exactly_when_sdk_and_server_have_them(self):
        cited = self.explicit_conclusion_with_citations()
        sdk_has_citations = "source_message_ids" in inspect.signature(Conclusion).parameters
        for version, schemas, expected in (
            ("3.8.0", None, True),
            ("3.4.1", None, False),
            # A main-branch build: the last release's version, the new model.
            ("3.4.1", {"Conclusion": {"properties": {"source_message_ids": {}}}}, True),
            ("development", None, False),
        ):
            with self.subTest(version=version, schemas=bool(schemas)):
                self.calls.clear()
                self.server_version, self.openapi_schemas = version, schemas
                result = self.collect_detail()
                self.assertTrue(result["ok"], result)
                available = expected and sdk_has_citations
                self.assertEqual(result["capabilities"]["citations"], available)
                message_reads = [call[1] for call in self.calls if call[0] == "GET" and "/messages/" in call[1]]
                if available:
                    self.assertEqual([item["id"] for item in result["cited_messages"]], [item["id"] for item in cited])
                    self.assertEqual(message_reads, [f"{SESSION_ROOT}/messages/{item['id']}" for item in cited])
                else:
                    self.assertEqual(result["cited_messages"], [])
                    self.assertEqual(message_reads, [])

    def test_one_missing_cited_message_keeps_the_rest(self):
        if "source_message_ids" not in inspect.signature(Conclusion).parameters:
            self.skipTest("honcho-ai before 2.8 drops source_message_ids")
        cited = self.explicit_conclusion_with_citations()
        self.server_version = "3.8.0"
        self.failures[f"{SESSION_ROOT}/messages/{cited[0]['id']}"] = 404
        result = self.collect_detail()
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"], "partial")
        self.assertEqual([item["id"] for item in result["cited_messages"]], [cited[1]["id"]])
        self.assertEqual([error["scope"] for error in result["errors"]].count("provenance.citations"), 1)
        self.assertEqual(result["item"]["id"], "conclusion-fixture")

    def test_sdk_default_retry_policy_does_not_replay_ambiguous_uploads(self):
        # Use the real SDK's default retry policy, not the zero-retry fixture.
        self.client = Honcho(
            base_url="http://honcho.invalid", environment="local", api_key="fixture-only",
            workspace_id=WORKSPACE, http_client=self.http,
        )
        path = f"{SESSION_ROOT}/messages/upload"
        for failure in (503, httpx.ReadTimeout("Synthetic lost response")):
            with self.subTest(failure=type(failure).__name__):
                self.calls.clear()
                self.failures[path] = failure
                tickets = []
                request = plugin_api.UploadTicketRequest(
                    stored_session_id="fixture-hermes", filename="fixture.txt",
                    content_type="text/plain", size=len(b"fixture upload"), source_kind="file",
                )
                deps = dict(config_factory=lambda: self.config, client_factory=lambda _: self.client, session_metadata_loader=lambda _: {})
                prepared = plugin_api._collect_upload_ticket(request, **deps, ticket_store=lambda ticket: (tickets.append(ticket), "fixture-ticket")[1])
                self.assertEqual(prepared["state"], "ready")
                result = plugin_api._collect_upload(tickets[0], filename="fixture.txt", content_type="text/plain", content=b"fixture upload", **deps)
                self.assertEqual(result["state"], "outcome_unknown")
                self.assertIsNone(result["committed"])
                self.assertEqual(sum(call[1] == path for call in self.calls), 1)
