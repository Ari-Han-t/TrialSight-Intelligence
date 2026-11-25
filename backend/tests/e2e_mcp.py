"""End-to-end check of the Claude integration against a RUNNING TrialSight server (real database, real embeddings).

    TS_E2E_URL=http://127.0.0.1:8000 TS_E2E_FRONTEND=http://localhost:5173 python tests/e2e_mcp.py
    TS_E2E_ASK=1      also makes ONE live `ask` call (uses model quota; a rate-limit error is reported, not failed)
    TS_E2E_SLOW=1     also waits 62 s to check that an authorization code expires
    TS_E2E_CLEANUP=1  deletes the throwaway user afterwards (needs DATABASE_URL, i.e. run from backend/) and verifies zero rows remain

The server must run with FRONTEND_URL (or the first FRONTEND_ORIGINS entry) equal to TS_E2E_FRONTEND so the consent redirect can be
checked. It creates one throwaway user (phase-d-<random>@example.com), one project and one tiny PDF. It plays both the MCP client
and the browser; the consent page itself is exercised through the JSON endpoints it uses.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import sys
import textwrap
import time
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

BASE = os.getenv("TS_E2E_URL", "").rstrip("/")
FRONTEND = os.getenv("TS_E2E_FRONTEND", "").rstrip("/")
REDIRECT = "http://localhost:53682/callback"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
passed = 0

try:  # collected by pytest as a single skipped test when no server is configured
    import pytest

    @pytest.mark.skipif(not BASE, reason="set TS_E2E_URL to run against a live server")
    def test_mcp_end_to_end():
        main()
except ImportError:  # pragma: no cover
    pass


def check(label: str, ok: bool, detail: str = "") -> None:
    global passed
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' - ' + detail) if detail and not ok else ''}")
    if not ok:
        raise AssertionError(label)
    passed += 1


def pkce() -> tuple[str, str]:
    v = secrets.token_urlsafe(48)
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")


def tiny_paper() -> bytes:
    import pymupdf

    sections = [
        ("Abstract", "We tested drug X versus placebo in adults with condition Y."),
        ("Methods", "Adults were randomised 1:1 to drug X or placebo using sealed opaque envelopes. Sample size was 240 participants. "
                    "Participants and investigators were blinded. Follow-up lasted 28 days."),
        ("Results", "The primary outcome of hospital admission occurred in 20 of 100 participants in the drug X group versus 40 of 100 "
                    "in the placebo group. Nausea was the most common adverse event."),
    ]
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    page.insert_text((72, y), "A Randomised Trial of Drug X in Adults", fontsize=20)
    y += 40
    for heading, body in sections:
        page.insert_text((72, y), heading, fontsize=12)
        y += 16
        for line in textwrap.wrap(body, 90):
            page.insert_text((72, y), line, fontsize=10)
            y += 13
        y += 14
    return doc.tobytes()


def tool(api: httpx.Client, token: str, name: str, args: dict | None = None, id_: int = 2) -> tuple[bool, dict | str]:
    r = api.post("/mcp", headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"},
                 json={"jsonrpc": "2.0", "id": id_, "method": "tools/call", "params": {"name": name, "arguments": args or {}}})
    assert r.status_code == 200, (r.status_code, r.text[:300])
    res = r.json()["result"]
    if res["isError"]:
        return True, res["content"][0]["text"]
    data = res.get("structuredContent") or json.loads(res["content"][0]["text"])
    return False, (data["result"] if list(data) == ["result"] else data)


def cleanup(email: str) -> None:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from sqlalchemy import text

    from app.core.config import get_settings
    from app.core.db import direct_url, make_engine

    engine = make_engine(direct_url(get_settings().database_url))
    with engine.begin() as conn:
        uid = conn.execute(text("select id from users where email = :e"), {"e": email}).scalar()
        conn.execute(text("delete from users where email = :e"), {"e": email})
        remaining = {}
        if uid:
            for (table,) in conn.execute(text(
                    "select table_name from information_schema.columns where table_schema = current_schema() and column_name = 'user_id'")).all():
                n = conn.execute(text(f'select count(*) from "{table}" where user_id = :u'), {"u": uid}).scalar()
                if n:
                    remaining[table] = n
        left = conn.execute(text("select count(*) from users where email = :e"), {"e": email}).scalar()
    engine.dispose()
    check("throwaway user and all of its rows are gone", left == 0 and not remaining, str(remaining))


def main() -> None:
    assert BASE, "set TS_E2E_URL"
    web = httpx.Client(base_url=BASE, follow_redirects=False, timeout=60)  # the "browser"
    api = httpx.Client(base_url=BASE, follow_redirects=False, timeout=180)  # the MCP client

    email, pw = f"phase-d-{secrets.token_hex(4)}@example.com", "pw-" + secrets.token_hex(8)
    print(f"throwaway user: {email}")
    try:
        run(web, api, email, pw)
    finally:
        if os.getenv("TS_E2E_CLEANUP"):
            cleanup(email)
    print(f"\nAll {passed} end-to-end checks passed.")


def run(web: httpx.Client, api: httpx.Client, email: str, pw: str) -> None:
    r = api.post("/auth/signup", json={"email": email, "password": pw})
    check("sign up the test user", r.status_code == 201, r.text)
    jwt_h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    pid = api.post("/projects", json={"name": "phase-d e2e"}, headers=jwt_h).json()["id"]
    up = api.post(f"/projects/{pid}/documents/upload", headers=jwt_h, files={"file": ("trial.pdf", tiny_paper(), "application/pdf")})
    check("upload a paper", up.status_code == 202, up.text)
    doc_id = up.json()["document"]["id"]
    for _ in range(60):
        if api.get(f"/documents/{doc_id}", headers=jwt_h).json()["status"] in ("ready", "failed"):
            break
        time.sleep(2)
    check("paper is ingested", api.get(f"/documents/{doc_id}", headers=jwt_h).json()["status"] == "ready")

    # 1. discovery
    r = api.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}, headers=MCP_HEADERS)
    www = r.headers.get("www-authenticate", "")
    m = re.search(r'resource_metadata="([^"]+)"', www)
    check("401 from /mcp carries resource_metadata", r.status_code == 401 and bool(m), www)
    prm = httpx.get(m.group(1)).json()
    resource = prm["resource"]
    check("protected resource metadata", resource.endswith("/mcp") and bool(prm["authorization_servers"]), str(prm))
    issuer = prm["authorization_servers"][0]
    p = urlparse(issuer)
    meta = httpx.get(f"{p.scheme}://{p.netloc}/.well-known/oauth-authorization-server{p.path}").json()
    meta_root = httpx.get(f"{p.scheme}://{p.netloc}/.well-known/oauth-authorization-server").json()
    check("AS metadata (path form and root form)", meta["issuer"] == issuer == meta_root["issuer"], str(meta))
    check("S256 is the only PKCE method", meta["code_challenge_methods_supported"] == ["S256"])
    check("/mcp answers without a redirect", api.get("/mcp").status_code == 401)

    # 2. dynamic client registration
    reg = httpx.post(meta["registration_endpoint"], json={
        "redirect_uris": [REDIRECT], "client_name": "E2E client", "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]})
    check("DCR (public client)", reg.status_code == 201, reg.text)
    cid = reg.json()["client_id"]
    bad = httpx.post(meta["registration_endpoint"], json={"redirect_uris": ["http://evil.example/cb"], "client_name": "x"})
    check("DCR rejects a non-loopback http redirect", bad.status_code == 400 and bad.json()["error"] == "invalid_redirect_uri", bad.text)

    def authorize_url(challenge, **over):
        q = {"client_id": cid, "redirect_uri": REDIRECT, "response_type": "code", "code_challenge": challenge,
             "code_challenge_method": "S256", "state": "xyz", "resource": resource, **over}
        return meta["authorization_endpoint"] + "?" + urlencode({k: v for k, v in q.items() if v is not None})

    def run_browser_flow(challenge, decision="allow", check_consent_url=False):
        r = web.get(authorize_url(challenge))
        assert r.status_code == 302, (r.status_code, r.text)
        loc = r.headers["location"]
        if check_consent_url and FRONTEND:
            check("authorize redirects to the web app's consent page", loc.startswith(f"{FRONTEND}/oauth/consent?req="), loc)
        req = parse_qs(urlparse(loc).query)["req"][0]
        if check_consent_url:
            check("consent info needs a signed-in user", web.get("/oauth/consent/info", params={"req": req}).status_code == 401)
            info = web.get("/oauth/consent/info", params={"req": req}, headers=jwt_h)
            check("consent info names the client and redirect host", info.status_code == 200 and info.json()["client_name"] == "E2E client"
                  and info.json()["redirect_host"] == "localhost:53682" and info.json()["email"] == email, info.text)
        done = web.post("/oauth/consent/decision", json={"req": req, "decision": decision}, headers=jwt_h)
        assert done.status_code == 200, done.text
        return done.json()["redirect_url"]

    # 3. negative authorize cases
    _, ch = pkce()
    r = web.get(authorize_url(ch, redirect_uri="https://evil.example/cb"))
    check("unregistered redirect_uri is rejected, not redirected", r.status_code == 400 and "location" not in r.headers)
    check("wrong resource is rejected", web.get(authorize_url(ch, resource=BASE + "/not-mcp")).status_code == 400)
    check("PKCE plain is rejected", "consent" not in web.get(authorize_url(ch, code_challenge_method="plain")).headers.get("location", ""))
    check("missing code_challenge is rejected", "consent" not in web.get(authorize_url(None)).headers.get("location", ""))

    # 4. happy path
    verifier, challenge = pkce()
    cb = run_browser_flow(challenge, check_consent_url=True)
    q = parse_qs(urlparse(cb).query)
    check("callback has a code and the untouched state", cb.startswith(REDIRECT) and q["state"] == ["xyz"] and "code" in q)
    code = q["code"][0]

    def token_req(**f):
        return httpx.post(meta["token_endpoint"], data={"client_id": cid, **f})

    r = token_req(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=secrets.token_urlsafe(48))
    check("wrong code_verifier fails", r.status_code == 400 and r.json()["error"] == "invalid_grant", r.text)
    r = token_req(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=verifier)
    check("code is single use (consumed by the failed attempt)", r.status_code == 400, r.text)

    verifier, challenge = pkce()
    code = parse_qs(urlparse(run_browser_flow(challenge)).query)["code"][0]
    r = token_req(grant_type="authorization_code", code=code, redirect_uri="http://localhost:1/other", code_verifier=verifier)
    check("redirect_uri mismatch at /token fails", r.status_code == 400, r.text)

    verifier, challenge = pkce()
    code = parse_qs(urlparse(run_browser_flow(challenge)).query)["code"][0]
    r = token_req(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=verifier)
    check("code + correct verifier gives tokens", r.status_code == 200, r.text)
    tok = r.json()
    check("token shape", tok["access_token"].startswith("tsat_") and tok["refresh_token"].startswith("tsrt_") and tok["expires_in"] == 3600)
    check("reused code fails", token_req(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=verifier).status_code == 400)

    # 5. use the access token on /mcp
    h = {**MCP_HEADERS, "Authorization": f"Bearer {tok['access_token']}"}
    init = api.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "1"}}})
    check("initialize with the OAuth access token", init.status_code == 200 and init.json()["result"]["serverInfo"]["name"] == "trialsight", init.text[:200])
    lst = api.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, headers=h)
    names = {t["name"] for t in lst.json()["result"]["tools"]}
    check("tools/list shows all eight tools", names == {"list_projects", "list_documents", "search_evidence", "ask", "get_evidence_table",
                                                         "get_risk_of_bias", "get_forest_data", "fetch_trial"}, str(names))
    check("every tool has a description and an input schema", all(t["description"] and t["inputSchema"] for t in lst.json()["result"]["tools"]))
    err, projects = tool(api, tok["access_token"], "list_projects")
    check("list_projects sees only the signed-in user's project", not err and [x["project_id"] for x in projects] == [pid], str(projects))
    err, docs = tool(api, tok["access_token"], "list_documents", {"project_id": pid})
    check("list_documents", not err and len(docs) == 1 and docs[0]["status"] == "ready", str(docs))
    err, found = tool(api, tok["access_token"], "search_evidence", {"project_id": pid, "query": "sealed opaque envelopes randomisation", "top_k": 3})
    check("search_evidence returns passages with page and quote", not err and found["passages"] and found["passages"][0]["page"] == "1"
          and "sealed" in found["passages"][0]["quote"], str(found)[:300])
    err, msg = tool(api, tok["access_token"], "get_evidence_table", {"project_id": pid})
    check("get_evidence_table (not extracted yet) explains how to create it", not err and msg["rows"] == [] and "web app" in msg["note"])
    err, msg = tool(api, tok["access_token"], "get_forest_data", {"project_id": pid})
    check("get_forest_data on an empty table", not err and msg["studies"] == [] and msg["disclaimer"])
    err, msg = tool(api, tok["access_token"], "list_documents", {"project_id": "00000000-0000-0000-0000-000000000000"})
    check("another account's or unknown project id is refused", err and "No project with that id" in msg, str(msg))
    apps = api.get("/connected-apps", headers=jwt_h).json()
    check("connected apps lists the client", any(a["client_id"] == cid and a["client_name"] == "E2E client" for a in apps), str(apps))

    if os.getenv("TS_E2E_ASK"):
        err, out = tool(api, tok["access_token"], "ask", {"project_id": pid, "question": "How were participants randomised?"})
        if err:
            print(f"NOTE  live ask returned a tool error (reported, not a failure): {str(out)[:200]}")
        else:
            check("live ask returns a cited, verified answer", bool(out["answer"]) and out["verification"] is not None and bool(out["model"]), str(out)[:300])
            print(f"      model: {out['model']}  citations: {len(out['citations'])}  verification: {out['verification']['status']}")

    # 6. refresh rotation and reuse detection
    r = token_req(grant_type="refresh_token", refresh_token=tok["refresh_token"])
    check("refresh gives new tokens", r.status_code == 200, r.text)
    new = r.json()
    check("refresh token rotated", new["refresh_token"] != tok["refresh_token"])
    r = token_req(grant_type="refresh_token", refresh_token=tok["refresh_token"])
    check("old refresh token rejected", r.status_code == 400 and r.json()["error"] == "invalid_grant", r.text)
    check("old access token rejected", api.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=h).status_code == 401)
    h2 = {**MCP_HEADERS, "Authorization": f"Bearer {new['access_token']}"}
    check("reuse of a rotated refresh token revoked the new pair too",
          api.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=h2).status_code == 401)

    # 7. revocation
    verifier, challenge = pkce()
    code = parse_qs(urlparse(run_browser_flow(challenge)).query)["code"][0]
    tok = token_req(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=verifier).json()
    h3 = {**MCP_HEADERS, "Authorization": f"Bearer {tok['access_token']}"}
    lst_req = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
    check("fresh token works", api.post("/mcp", json=lst_req, headers=h3).status_code == 200)
    r = httpx.post(meta["revocation_endpoint"], data={"token": tok["refresh_token"], "client_id": cid})
    check("revocation endpoint answers 200", r.status_code == 200, r.text)
    check("access denied after revoke", api.post("/mcp", json=lst_req, headers=h3).status_code == 401)

    # 8. deny, and disconnecting from the web app
    cb = run_browser_flow(pkce()[1], decision="deny")
    check("deny redirects with access_denied and state", "error=access_denied" in cb and "state=xyz" in cb and "code=" not in cb)
    verifier, challenge = pkce()
    code = parse_qs(urlparse(run_browser_flow(challenge)).query)["code"][0]
    tok = token_req(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, code_verifier=verifier).json()
    h4 = {**MCP_HEADERS, "Authorization": f"Bearer {tok['access_token']}"}
    r = api.delete(f"/connected-apps/{cid}", headers=jwt_h)
    check("Disconnect from the web app revokes the grant", r.status_code == 204 and api.post("/mcp", json=lst_req, headers=h4).status_code == 401, r.text)

    # 9. API keys
    created = api.post("/api-keys", json={"name": "e2e"}, headers=jwt_h)
    check("create an API key", created.status_code == 201 and created.json()["key"].startswith("tsk_"), created.text)
    key = created.json()["key"]
    check("the key is not listed again", key not in api.get("/api-keys", headers=jwt_h).text)
    r = api.post("/mcp", json=lst_req, headers={**MCP_HEADERS, "Authorization": f"Bearer {key}"})
    check("API key opens /mcp", r.status_code == 200 and "search_evidence" in r.text, r.text[:200])
    err, found = tool(api, key, "search_evidence", {"project_id": pid, "query": "nausea adverse event"})
    check("search_evidence with the API key", not err and found["passages"], str(found)[:200])
    check("bogus token is 401 with invalid_token", 'error="invalid_token"' in api.post(
        "/mcp", json=lst_req, headers={**MCP_HEADERS, "Authorization": "Bearer tsat_bogus"}).headers.get("www-authenticate", ""))
    check("revoke the key", api.delete(f"/api-keys/{created.json()['id']}", headers=jwt_h).status_code == 204)
    check("revoked key is refused", api.post("/mcp", json=lst_req, headers={**MCP_HEADERS, "Authorization": f"Bearer {key}"}).status_code == 401)

    # 10. optional: authorization code expiry (60 s)
    if os.getenv("TS_E2E_SLOW"):
        reg2 = httpx.post(meta["registration_endpoint"], json={"redirect_uris": [REDIRECT], "client_name": "E2E client 2",
                                                               "token_endpoint_auth_method": "none"}).json()
        cid2 = reg2["client_id"]
        verifier, challenge = pkce()
        q = {"client_id": cid2, "redirect_uri": REDIRECT, "response_type": "code", "code_challenge": challenge, "code_challenge_method": "S256", "state": "s"}
        loc = web.get(meta["authorization_endpoint"] + "?" + urlencode(q)).headers["location"]
        url = web.post("/oauth/consent/decision", json={"req": parse_qs(urlparse(loc).query)["req"][0], "decision": "allow"}, headers=jwt_h).json()["redirect_url"]
        code = parse_qs(urlparse(url).query)["code"][0]
        time.sleep(62)
        r = httpx.post(meta["token_endpoint"], data={"client_id": cid2, "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
                                                     "code_verifier": verifier})
        check("code expires after 60 seconds", r.status_code == 400 and "expired" in r.text, r.text)


if __name__ == "__main__":
    try:
        main()
    except AssertionError as e:
        print("FAILED:", e)
        sys.exit(1)
