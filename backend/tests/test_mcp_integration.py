"""MCP endpoint, API keys and the OAuth 2.1 flow against the database (TRIALSIGHT_INTEGRATION=1), in the throwaway schema.

The LLM is replaced by scripted fakes; no network call is made (ClinicalTrials.gov is stubbed)."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlencode, urlparse

import pytest
from sqlalchemy import select, text, update

from app.agent import stream
from app.core.config import get_settings
from app.mcp_api import oauth, server
from app.models.orm import ApiKey, OAuthCode, OAuthToken, User
from app.services import ctgov
from tests.fakes import FakeRouter, tool_call
from tests.fakes import client as llm_client
from tests.fakes import text as fake_text
from tests.test_integration import new_project, signup
from tests.test_phase_b_integration import chunk_ids, extraction_handler, paper, rig, start_job  # noqa: F401  (rig is a fixture)

REDIRECT = "http://localhost:53682/callback"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture()
def api(test_schema, monkeypatch):
    """The whole app with its lifespan running (the MCP session manager needs it), and a fake embedder."""
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.services import embeddings, ingestion
    from tests.conftest import FakeEmbedder

    monkeypatch.setenv("PUBLIC_BASE_URL", "https://api.test")
    monkeypatch.setenv("FRONTEND_URL", "https://app.test")
    get_settings.cache_clear()
    embeddings.set_embedder(FakeEmbedder())
    ingestion.set_runner(ingestion.JobRunner(ingestion.InlineExecutor()))
    try:
        with TestClient(create_app(), base_url="https://api.test", follow_redirects=False) as c:
            yield c
    finally:
        embeddings.set_embedder(None)
        ingestion.set_runner(None)
        get_settings.cache_clear()


def rpc(method, params=None, id_=1):
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}


def call_tool(api, token, name, arguments=None):
    r = api.post("/mcp", json=rpc("tools/call", {"name": name, "arguments": arguments or {}}),
                 headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    body = result["content"][0]["text"] if result["content"] else ""
    if result["isError"]:
        return True, body
    data = result.get("structuredContent") or json.loads(body)
    return False, (data["result"] if list(data) == ["result"] else data)  # list results are wrapped by FastMCP


def make_key(api, headers, name="k"):
    r = api.post("/api-keys", json={"name": name}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def user_with_paper(api):
    h = signup(api, f"mcp-{uuid.uuid4().hex[:8]}@example.com")
    pid = new_project(api, h)
    r = api.post(f"/projects/{pid}/documents/upload", headers=h, files={"file": ("p.pdf", paper(), "application/pdf")})
    assert r.status_code == 202, r.text
    return h, pid, make_key(api, h)["key"]


# ------------------------------------------------------------------------------ API keys

def test_api_key_lifecycle(api, db):
    h = signup(api, f"k-{uuid.uuid4().hex[:8]}@example.com")
    created = make_key(api, h, "laptop")
    key = created["key"]
    assert key.startswith("tsk_") and created["prefix"] == key[:12] and created["name"] == "laptop"

    listing = api.get("/api-keys", headers=h).json()
    assert len(listing) == 1 and "key" not in listing[0] and listing[0]["last_used_at"] is None
    assert key not in json.dumps(listing)

    # stored as a SHA-256 digest only
    row = db.scalar(select(ApiKey).where(ApiKey.id == uuid.UUID(created["id"])))
    assert row.key_hash == hashlib.sha256(key.encode()).hexdigest() and key not in (row.key_hash, row.key_prefix)

    r = api.post("/mcp", json=rpc("tools/list"), headers={**MCP_HEADERS, "Authorization": f"Bearer {key}"})
    assert r.status_code == 200 and {t["name"] for t in r.json()["result"]["tools"]} == {
        "list_projects", "list_documents", "search_evidence", "ask", "get_evidence_table", "get_risk_of_bias", "get_forest_data", "fetch_trial"}
    assert api.get("/api-keys", headers=h).json()[0]["last_used_at"] is not None

    other = signup(api, f"k2-{uuid.uuid4().hex[:8]}@example.com")
    assert api.delete(f"/api-keys/{created['id']}", headers=other).status_code == 404  # not someone else's key
    assert api.delete(f"/api-keys/{created['id']}", headers=h).status_code == 204
    assert api.delete(f"/api-keys/{created['id']}", headers=h).status_code == 404
    assert api.get("/api-keys", headers=h).json() == []
    r = api.post("/mcp", json=rpc("tools/list"), headers={**MCP_HEADERS, "Authorization": f"Bearer {key}"})
    assert r.status_code == 401


def test_api_key_limit_and_auth_required(api, monkeypatch):
    assert api.post("/api-keys", json={"name": "x"}).status_code == 401
    monkeypatch.setenv("MAX_API_KEYS_PER_USER", "2")
    get_settings.cache_clear()
    h = signup(api, f"lim-{uuid.uuid4().hex[:8]}@example.com")
    make_key(api, h), make_key(api, h)
    r = api.post("/api-keys", json={"name": "third"}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "too_many_keys"
    assert api.post("/api-keys", json={"name": " "}, headers=h).status_code in (409, 422)


# ------------------------------------------------------------------------------ 401 shape and metadata

def test_unauthorized_responses_point_to_resource_metadata(api):
    r = api.post("/mcp", json=rpc("tools/list"), headers=MCP_HEADERS)
    assert r.status_code == 401
    www = r.headers["www-authenticate"]
    assert www == 'Bearer realm="trialsight", resource_metadata="https://api.test/.well-known/oauth-protected-resource/mcp"'
    bad = api.post("/mcp", json=rpc("tools/list"), headers={**MCP_HEADERS, "Authorization": "Bearer tsat_nope"})
    assert bad.status_code == 401 and bad.headers["www-authenticate"].endswith(', error="invalid_token"')
    assert api.post("/mcp", json=rpc("tools/list"), headers={**MCP_HEADERS, "Authorization": "Bearer tsk_" + "x" * 40}).status_code == 401
    assert api.post("/mcp", json=rpc("tools/list"), headers={**MCP_HEADERS, "Authorization": "Basic abc"}).status_code == 401


def test_mcp_path_has_no_redirect_and_metadata_documents(api):
    assert api.get("/mcp").status_code == 401  # reaches the auth layer, no 307 to /mcp/
    for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
        d = api.get(path).json()
        assert d["resource"] == "https://api.test/mcp" and d["authorization_servers"] == ["https://api.test/oauth"]
    for path in ("/.well-known/oauth-authorization-server", "/.well-known/oauth-authorization-server/oauth"):
        d = api.get(path).json()
        assert d["issuer"] == "https://api.test/oauth" and d["code_challenge_methods_supported"] == ["S256"]
        assert d["token_endpoint"] == "https://api.test/oauth/token" and "none" in d["token_endpoint_auth_methods_supported"]


def test_mcp_rate_limit(api, monkeypatch):
    monkeypatch.setenv("RL_MCP_PER_MINUTE", "3")
    get_settings.cache_clear()
    h = signup(api, f"rl-{uuid.uuid4().hex[:8]}@example.com")
    key = make_key(api, h)["key"]
    codes = [api.post("/mcp", json=rpc("tools/list"), headers={**MCP_HEADERS, "Authorization": f"Bearer {key}"}).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]


# ------------------------------------------------------------------------------ tools and isolation

def test_tools_return_owner_data_and_are_isolated(api, rig):  # noqa: F811
    ha, pa, key_a = user_with_paper(api)
    hb, pb, key_b = user_with_paper(api)

    err, plist = call_tool(api, key_a, "list_projects")
    assert not err and [p["project_id"] for p in plist] == [pa] and plist[0]["ready_documents"] == 1

    err, docs = call_tool(api, key_a, "list_documents", {"project_id": pa})
    assert not err and len(docs) == 1 and docs[0]["status"] == "ready" and docs[0]["title"].startswith("A Randomised Trial")

    err, found = call_tool(api, key_a, "search_evidence", {"project_id": pa, "query": "sealed opaque envelopes randomised", "top_k": 3})
    assert not err and found["passages"], found
    top = found["passages"][0]
    assert top["document_title"].startswith("A Randomised Trial") and top["page"] == "1" and top["quote"] and top["citation"] and top["chunk_id"]
    assert any("sealed" in p["quote"] for p in found["passages"])
    err, only_tables = call_tool(api, key_a, "search_evidence", {"project_id": pa, "query": "randomised", "filters": {"chunk_types": ["table"]}})
    assert not err and only_tables["passages"] == [] and only_tables["note"]

    # user B's key sees none of A's data through any tool
    err, mine = call_tool(api, key_b, "list_projects")
    assert [p["project_id"] for p in mine] == [pb]
    for name, args in [
        ("list_documents", {"project_id": pa}),
        ("search_evidence", {"project_id": pa, "query": "randomised"}),
        ("ask", {"project_id": pa, "question": "How were participants randomised?"}),
        ("get_evidence_table", {"project_id": pa}),
        ("get_risk_of_bias", {"project_id": pa}),
        ("get_forest_data", {"project_id": pa, "measure": "RR"}),
    ]:
        err, msg = call_tool(api, key_b, name, args)
        assert err and "No project with that id" in str(msg), (name, msg)
    err, msg = call_tool(api, key_b, "list_documents", {"project_id": "not-a-uuid"})
    assert err and "UUID" in str(msg)
    # a document id from another account used as a filter finds nothing
    doc_a = call_tool(api, key_a, "list_documents", {"project_id": pa})[1]
    err, leak = call_tool(api, key_b, "search_evidence", {"project_id": pb, "query": "randomised", "filters": {"document_ids": [doc_a[0]["document_id"]]}})
    assert not err and leak["passages"] == []


def test_work_product_tools(api, rig):  # noqa: F811
    h, pid, key = user_with_paper(api)
    err, empty = call_tool(api, key, "get_evidence_table", {"project_id": pid})
    assert not err and empty["rows"] == [] and "web app" in empty["note"] and empty["disclaimer"]
    err, rob0 = call_tool(api, key, "get_risk_of_bias", {"project_id": pid})
    assert not err and rob0["assessments"] == []

    start_job(api, h, pid, "evidence-table")
    start_job(api, h, pid, "risk-of-bias")
    err, table = call_tool(api, key, "get_evidence_table", {"project_id": pid})
    assert not err and len(table["rows"]) == 1 and table["disclaimer"] and table["job"]["status"] == "ready"
    cells = table["rows"][0]["cells"]
    assert cells["n_randomised"]["value"] == 240 and cells["n_randomised"]["citations"][0]["quote"] and cells["n_randomised"]["needs_review"] is False
    assert cells["primary_result"]["needs_review"] is True  # the invented "99 of 100" was flagged, not hidden
    err, rob = call_tool(api, key, "get_risk_of_bias", {"project_id": pid})
    assert not err and rob["assessments"][0]["domains"]["randomisation"]["judgement"] == "low" and rob["assessments"][0]["domains"]["randomisation"]["evidence"]
    err, fo = call_tool(api, key, "get_forest_data", {"project_id": pid, "measure": "RR"})
    assert not err and fo["studies"][0]["estimate"] == pytest.approx(0.5) and fo["disclaimer"]
    err, msg = call_tool(api, key, "get_forest_data", {"project_id": pid, "measure": "XX"})
    assert err


def test_ask_tool_runs_the_agent_and_respects_limits(api, rig, monkeypatch):  # noqa: F811
    h, pid, key = user_with_paper(api)

    def final(messages):
        cited = chunk_ids(messages)[0]
        return fake_text("Adults were randomised 1:1 to drug X or placebo ", f"[c:{cited}].")

    router = FakeRouter([[tool_call("search_evidence", {"query": "how were participants randomised"})], final],
                        chat_handler=lambda role, msgs: {"results": [{"i": 1, "verdict": "supported", "reason": "stated"}]})
    stream.set_llm_factory(lambda **kw: llm_client(router, **kw))
    err, out = call_tool(api, key, "ask", {"project_id": pid, "question": "How were participants randomised?"})
    assert not err, out
    assert "randomised 1:1" in out["answer"] and "[c:" in out["answer"]
    assert out["citations"][0]["page_start"] == 1 and out["citations"][0]["quote"] and out["citations"][0]["document_title"]
    assert out["verification"]["supported"] == 1 and out["verification"]["status"] == "ok"
    assert out["model"] == "fake:fake-120b" and out["usage"]["tool_calls"] == 1 and out["disclaimer"]
    # stored as a normal turn in the web app
    convs = api.get(f"/projects/{pid}/conversations", headers=h).json()
    assert convs[0]["turns"] == 1

    # the same per-user rate limit as the web endpoint applies
    monkeypatch.setenv("RL_ASK_PER_MINUTE", "1")
    get_settings.cache_clear()
    err, msg = call_tool(api, key, "ask", {"project_id": pid, "question": "And the funding?"})
    assert err and "Rate limit" in str(msg) and "seconds" in str(msg)

    err, msg = call_tool(api, key, "ask", {"project_id": pid, "question": "x"})
    assert err


def test_ask_tool_times_out_with_a_clear_message(api, rig, monkeypatch):  # noqa: F811
    h, pid, key = user_with_paper(api)
    monkeypatch.setenv("MCP_ASK_TIMEOUT_SECONDS", "0")
    get_settings.cache_clear()
    router = FakeRouter([[tool_call("search_evidence", {"query": "randomised"})], fake_text("Not found in the project's sources.")],
                        chat_handler=lambda role, msgs: {"results": []})
    stream.set_llm_factory(lambda **kw: llm_client(router, **kw))
    err, msg = call_tool(api, key, "ask", {"project_id": pid, "question": "How were participants randomised?"})
    assert err and "did not finish in time" in str(msg)


def test_ask_failure_is_reported_not_returned_as_an_answer(api, rig):  # noqa: F811
    from app.llm.router import LLMRouter

    h, pid, key = user_with_paper(api)
    bad = LLMRouter(__import__("app.core.config", fromlist=["Settings"]).Settings(_env_file=None), backends={})
    stream.set_llm_factory(lambda **kw: llm_client(bad, **kw))
    err, msg = call_tool(api, key, "ask", {"project_id": pid, "question": "How were participants randomised?"})
    assert err and "could not be answered" in str(msg)


def test_fetch_trial_is_read_only_lookup(api, monkeypatch):
    import pathlib

    data = json.loads((pathlib.Path(__file__).parent / "fixtures" / "ctgov_NCT04280705.json").read_text(encoding="utf-8"))
    seen = []
    monkeypatch.setattr(ctgov, "fetch_study", lambda nct: seen.append(nct) or data)
    h = signup(api, f"ft-{uuid.uuid4().hex[:8]}@example.com")
    key = make_key(api, h)["key"]
    before = api.get("/auth/me", headers=h).json()["storage"]["used_bytes"]
    err, out = call_tool(api, key, "fetch_trial", {"nct_id": "nct04280705"})
    assert not err and out["nct_id"] == "NCT04280705" and out["sections"] and "not in any TrialSight project" in out["note"] and seen == ["NCT04280705"]
    assert api.get("/projects", headers=h).json() == [] and api.get("/auth/me", headers=h).json()["storage"]["used_bytes"] == before
    err, msg = call_tool(api, key, "fetch_trial", {"nct_id": "NCT12"})
    assert err


# ------------------------------------------------------------------------------ OAuth flow

class OAuthFlow:
    """Plays the roles of the MCP client (claude.ai) and of the user's browser against the in-process app."""

    def __init__(self, api, headers):
        self.api, self.h = api, headers
        self.client_id = None

    def register(self, **over):
        body = {"redirect_uris": [REDIRECT], "client_name": "Test client", "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], **over}
        r = self.api.post("/oauth/register", json=body)
        if r.status_code == 201:
            self.client_id = r.json()["client_id"]
        return r

    @staticmethod
    def pkce():
        v = secrets.token_urlsafe(48)
        return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")

    def authorize(self, challenge, **over):
        q = {"client_id": self.client_id, "redirect_uri": REDIRECT, "response_type": "code", "code_challenge": challenge,
             "code_challenge_method": "S256", "state": "xyz", "resource": "https://api.test/mcp", **over}
        return self.api.get("/oauth/authorize?" + urlencode({k: v for k, v in q.items() if v is not None}))

    def consent(self, challenge, decision="allow", headers=None):
        r = self.authorize(challenge)
        assert r.status_code == 302, r.text
        loc = r.headers["location"]
        assert loc.startswith("https://app.test/oauth/consent?req=")
        req = parse_qs(urlparse(loc).query)["req"][0]
        info = self.api.get(f"/oauth/consent/info?req={req}", headers=headers or self.h)
        assert info.status_code == 200, info.text
        d = self.api.post("/oauth/consent/decision", json={"req": req, "decision": decision}, headers=headers or self.h)
        assert d.status_code == 200, d.text
        return req, d.json()["redirect_url"]

    def get_code(self, challenge):
        _, url = self.consent(challenge)
        q = parse_qs(urlparse(url).query)
        assert url.startswith(REDIRECT) and q["state"] == ["xyz"]
        return q["code"][0]

    def token(self, **f):
        return self.api.post("/oauth/token", data={"client_id": self.client_id, **f})

    def tokens(self):
        v, ch = self.pkce()
        code = self.get_code(ch)
        r = self.token(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=v)
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture()
def flow(api):
    h = signup(api, f"oa-{uuid.uuid4().hex[:8]}@example.com")
    f = OAuthFlow(api, h)
    assert f.register().status_code == 201
    return f


def mcp_status(api, access):
    return api.post("/mcp", json=rpc("tools/list"), headers={**MCP_HEADERS, "Authorization": f"Bearer {access}"}).status_code


def test_oauth_happy_path_and_token_shape(flow, api, db):
    tok = flow.tokens()
    assert tok["access_token"].startswith("tsat_") and tok["refresh_token"].startswith("tsrt_") and tok["expires_in"] == 3600 and tok["token_type"].lower() == "bearer"
    assert mcp_status(api, tok["access_token"]) == 200
    assert not call_tool(api, tok["access_token"], "list_projects")[0]
    # everything is stored hashed
    row = db.scalar(select(OAuthToken).order_by(OAuthToken.created_at.desc()))
    assert tok["access_token"] not in (row.access_hash, row.refresh_hash) and row.access_hash == hashlib.sha256(tok["access_token"].encode()).hexdigest()
    assert row.refresh_hash == hashlib.sha256(tok["refresh_token"].encode()).hexdigest()


def test_oauth_is_bound_to_the_consenting_user(flow, api):
    h_other = signup(api, f"oa3-{uuid.uuid4().hex[:8]}@example.com")
    pid_other = new_project(api, h_other)
    pid_mine = new_project(api, flow.h)
    tok = flow.tokens()
    err, projects = call_tool(api, tok["access_token"], "list_projects")
    ids = [p["project_id"] for p in projects]
    assert ids == [pid_mine] and pid_other not in ids
    err, msg = call_tool(api, tok["access_token"], "list_documents", {"project_id": pid_other})
    assert err


def test_authorize_rejects_bad_requests_without_redirecting(flow):
    _, ch = flow.pkce()
    r = flow.authorize(ch, redirect_uri="https://evil.example/cb")
    assert r.status_code == 400 and "location" not in r.headers
    r = flow.authorize(ch, resource="https://api.test/not-mcp")
    assert r.status_code == 400 and r.json()["error"] == "invalid_target"
    assert "/oauth/consent" not in flow.authorize(ch, code_challenge_method="plain").headers.get("location", "")
    assert "/oauth/consent" not in flow.authorize(None).headers.get("location", "")
    assert "/oauth/consent" not in flow.authorize(ch, response_type="token").headers.get("location", "")
    unknown = OAuthFlow(flow.api, flow.h)
    unknown.client_id = "does-not-exist"
    assert unknown.authorize(ch).status_code == 400


def test_dynamic_registration_validates_redirect_uris(api):
    f = OAuthFlow(api, {})
    for uri in ("http://evil.example/cb", "https://claude.ai/cb#x", "javascript:alert(1)"):
        r = f.register(redirect_uris=[uri])
        assert r.status_code == 400 and r.json()["error"] == "invalid_redirect_uri", (uri, r.text)
    assert f.register(redirect_uris=[]).status_code == 400
    assert f.register(redirect_uris=[f"https://c{i}.example/cb" for i in range(11)]).status_code == 400
    ok = f.register(redirect_uris=["https://claude.ai/api/mcp/auth_callback", "http://127.0.0.1:9/cb"], client_name="  Claude  ")
    assert ok.status_code == 201 and ok.json()["client_name"] == "Claude"


def test_pkce_failures_and_single_use_codes(flow):
    v, ch = flow.pkce()
    code = flow.get_code(ch)
    r = flow.token(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=secrets.token_urlsafe(48))
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
    # the failed attempt consumed the code
    r = flow.token(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=v)
    assert r.status_code == 400

    v, ch = flow.pkce()
    code = flow.get_code(ch)
    r = flow.token(grant_type="authorization_code", code=code, redirect_uri="http://localhost:1/other", code_verifier=v)
    assert r.status_code == 400  # redirect_uri must match the authorization request

    v, ch = flow.pkce()
    code = flow.get_code(ch)
    assert flow.token(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=v).status_code == 200
    assert flow.token(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=v).status_code == 400  # replay

    # a code issued to one client cannot be redeemed by another
    v, ch = flow.pkce()
    code = flow.get_code(ch)
    other = OAuthFlow(flow.api, flow.h)
    other.register()
    assert other.token(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=v).status_code == 400


def test_authorization_code_expires_after_60_seconds(flow, db):
    v, ch = flow.pkce()
    code = flow.get_code(ch)
    db.execute(update(OAuthCode).where(OAuthCode.code_hash == hashlib.sha256(code.encode()).hexdigest())
               .values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()
    r = flow.token(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=v)
    assert r.status_code == 400 and "expired" in r.text.lower()
    assert oauth.CODE_TTL == 60


def test_refresh_rotation_and_reuse_detection(flow, api):
    tok = flow.tokens()
    r = flow.token(grant_type="refresh_token", refresh_token=tok["refresh_token"])
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["refresh_token"] != tok["refresh_token"] and new["access_token"] != tok["access_token"]
    assert mcp_status(api, tok["access_token"]) == 401  # rotated out
    assert mcp_status(api, new["access_token"]) == 200
    # presenting the old refresh token again is treated as theft: the whole chain dies
    r = flow.token(grant_type="refresh_token", refresh_token=tok["refresh_token"])
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
    assert mcp_status(api, new["access_token"]) == 401
    assert flow.token(grant_type="refresh_token", refresh_token=new["refresh_token"]).status_code == 400


def test_expired_tokens_are_rejected(flow, api, db):
    tok = flow.tokens()
    h = hashlib.sha256(tok["access_token"].encode()).hexdigest()
    db.execute(update(OAuthToken).where(OAuthToken.access_hash == h).values(access_expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()
    assert mcp_status(api, tok["access_token"]) == 401
    db.execute(update(OAuthToken).where(OAuthToken.access_hash == h).values(refresh_expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    db.commit()
    assert flow.token(grant_type="refresh_token", refresh_token=tok["refresh_token"]).status_code == 400


def test_refresh_token_is_bound_to_its_client(flow, api):
    tok = flow.tokens()
    other = OAuthFlow(api, flow.h)
    other.register()
    assert other.token(grant_type="refresh_token", refresh_token=tok["refresh_token"]).status_code == 400
    assert mcp_status(api, tok["access_token"]) == 200


def test_revocation(flow, api):
    tok = flow.tokens()
    assert mcp_status(api, tok["access_token"]) == 200
    # a public client (no secret) can revoke; unknown tokens still answer 200 (RFC 7009)
    assert api.post("/oauth/revoke", data={"token": "tsat_unknown", "client_id": flow.client_id}).status_code == 200
    other = OAuthFlow(api, flow.h)
    other.register()
    assert api.post("/oauth/revoke", data={"token": tok["refresh_token"], "client_id": other.client_id}).status_code == 200
    assert mcp_status(api, tok["access_token"]) == 200  # another client's revoke is ignored
    assert api.post("/oauth/revoke", data={"token": tok["refresh_token"]}).status_code == 401  # client authentication required
    assert api.post("/oauth/revoke", data={"client_id": flow.client_id}).status_code == 400
    r = api.post("/oauth/revoke", data={"token": tok["refresh_token"], "client_id": flow.client_id})
    assert r.status_code == 200
    assert mcp_status(api, tok["access_token"]) == 401  # revoking the refresh token kills the access token too
    assert flow.token(grant_type="refresh_token", refresh_token=tok["refresh_token"]).status_code == 400


def test_consent_requires_the_signed_in_user_and_a_live_request(flow, api):
    _, ch = flow.pkce()
    r = flow.authorize(ch)
    req = parse_qs(urlparse(r.headers["location"]).query)["req"][0]
    assert api.get(f"/oauth/consent/info?req={req}").status_code == 401
    assert api.post("/oauth/consent/decision", json={"req": req, "decision": "allow"}).status_code == 401
    info = api.get(f"/oauth/consent/info?req={req}", headers=flow.h).json()
    assert info["client_name"] == "Test client" and info["redirect_host"] == "localhost:53682" and info["email"].startswith("oa-")
    assert api.post("/oauth/consent/decision", json={"req": req, "decision": "maybe"}, headers=flow.h).status_code == 422
    deny = api.post("/oauth/consent/decision", json={"req": req, "decision": "deny"}, headers=flow.h).json()["redirect_url"]
    q = parse_qs(urlparse(deny).query)
    assert deny.startswith(REDIRECT) and q["error"] == ["access_denied"] and q["state"] == ["xyz"] and "code" not in q
    # a request is decided exactly once
    assert api.post("/oauth/consent/decision", json={"req": req, "decision": "allow"}, headers=flow.h).status_code == 404
    assert api.get(f"/oauth/consent/info?req={req}", headers=flow.h).status_code == 404
    assert api.get("/oauth/consent/info?req=never-issued-request-id", headers=flow.h).status_code == 404


def test_connected_apps_list_and_disconnect(flow, api):
    assert api.get("/connected-apps", headers=flow.h).json() == []
    tok = flow.tokens()
    apps = api.get("/connected-apps", headers=flow.h).json()
    assert [(a["client_id"], a["client_name"]) for a in apps] == [(flow.client_id, "Test client")]
    other = signup(api, f"oa4-{uuid.uuid4().hex[:8]}@example.com")
    assert api.get("/connected-apps", headers=other).json() == []
    assert api.delete(f"/connected-apps/{flow.client_id}", headers=other).status_code == 404  # not someone else's grant
    assert mcp_status(api, tok["access_token"]) == 200
    assert api.delete(f"/connected-apps/{flow.client_id}", headers=flow.h).status_code == 204
    assert mcp_status(api, tok["access_token"]) == 401
    assert flow.token(grant_type="refresh_token", refresh_token=tok["refresh_token"]).status_code == 400
    assert api.get("/connected-apps", headers=flow.h).json() == []
    assert api.delete(f"/connected-apps/{flow.client_id}", headers=flow.h).status_code == 404


def test_user_delete_cascades_to_keys_and_grants(flow, api, db):
    make_key(api, flow.h)
    flow.tokens()
    uid = db.scalar(select(User.id).where(User.email.like("oa-%")).order_by(User.created_at.desc()))
    db.execute(text("delete from users where id = :i"), {"i": uid})
    db.commit()
    for table in ("api_keys", "oauth_tokens", "oauth_codes"):
        assert db.execute(text(f"select count(*) from {table} where user_id = :i"), {"i": uid}).scalar() == 0


def test_oauth_endpoints_are_rate_limited(api, monkeypatch):
    monkeypatch.setenv("RL_OAUTH_REGISTER_PER_HOUR", "2")
    get_settings.cache_clear()
    f = OAuthFlow(api, {})
    assert [f.register().status_code for _ in range(3)] == [201, 201, 429]
    assert f.register().headers["retry-after"]


def test_lookalike_tokens_resolve_to_nobody(db):
    assert server.resolve_principal("tsk_" + "a" * 43) is None
    assert server.resolve_principal("tsat_" + "a" * 43) is None
    assert server.resolve_principal("something-else") is None
