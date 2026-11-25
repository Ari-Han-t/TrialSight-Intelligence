"""Database + API integration tests (TRIALSIGHT_INTEGRATION=1)."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import text

from app.core.config import get_settings
from app.services import ctgov

FIXTURE = Path(__file__).parent / "fixtures" / "ctgov_NCT04280705.json"


def make_pdf(extra: str = "") -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    page.insert_text((72, y), "A Randomised Trial of Drug X in Adults", fontsize=20)
    y += 40
    for heading, body in [
        ("Abstract", "We tested drug X versus placebo."),
        ("Introduction", "Condition Y is common."),
        ("Methods", f"Adults were randomised 1:1 to drug X or placebo. Sample size was 240 participants. {extra}"),
        ("Results", "The primary outcome of hospital admission occurred in 10% versus 20%. Nausea was the most common adverse event."),
    ]:
        page.insert_text((72, y), heading, fontsize=12)
        page.insert_text((72, y + 16), body[:95], fontsize=10)
        if len(body) > 95:
            page.insert_text((72, y + 30), body[95:190], fontsize=10)
        y += 50
    return doc.tobytes()


def signup(client, email: str) -> dict:
    r = client.post("/auth/signup", json={"email": email, "password": "correct-horse-1"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def new_project(client, headers) -> str:
    r = client.post("/projects", json={"name": "P"}, headers=headers)
    assert r.status_code == 201
    return r.json()["id"]


def upload(client, headers, pid, pdf: bytes, name="paper.pdf"):
    return client.post(f"/projects/{pid}/documents/upload", headers=headers, files={"file": (name, pdf, "application/pdf")})


def test_schema_has_expected_indexes(test_schema, db):
    rows = db.execute(
        text("select indexname, indexdef from pg_indexes where schemaname = :s and tablename = 'chunks'"), {"s": test_schema}
    ).all()
    defs = {n: d for n, d in rows}
    assert "hnsw" in defs["ix_chunks_embedding_hnsw"].lower() and "vector_cosine_ops" in defs["ix_chunks_embedding_hnsw"]
    assert "gin" in defs["ix_chunks_tsv"].lower()
    tsv = db.execute(
        text("select is_generated from information_schema.columns where table_schema=:s and table_name='chunks' and column_name='tsv'"),
        {"s": test_schema},
    ).scalar()
    assert tsv == "ALWAYS"


def test_auth_flow(client):
    uid = uuid.uuid4().hex[:8]
    email = f"user-{uid}@example.com"
    h = signup(client, email)
    assert client.post("/auth/signup", json={"email": email, "password": "correct-horse-1"}).status_code == 409
    assert client.post("/auth/login", json={"email": email, "password": "wrong-password"}).status_code == 401
    r = client.post("/auth/login", json={"email": email.upper(), "password": "correct-horse-1"})
    assert r.status_code == 200
    me = client.get("/auth/me", headers=h).json()
    assert me["email"] == email and me["storage"]["quota_bytes"] == get_settings().user_quota_bytes
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Bearer junk"}).status_code == 401


def test_upload_ingest_search_and_cleanup(client, db):
    h = signup(client, f"a-{uuid.uuid4().hex[:8]}@example.com")
    pid = new_project(client, h)
    pdf = make_pdf()
    r = upload(client, h, pid, pdf)
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["duplicate"] is False
    doc_id, job_id = body["document"]["id"], body["job"]["id"]

    job = client.get(f"/jobs/{job_id}", headers=h).json()
    assert job["status"] == "ready" and job["progress"] == 100
    doc = client.get(f"/documents/{doc_id}", headers=h).json()
    assert doc["status"] == "ready" and doc["page_count"] == 1 and doc["title"].startswith("A Randomised Trial")

    # duplicate upload is detected by sha256
    dup = upload(client, h, pid, pdf).json()
    assert dup["duplicate"] is True and dup["document"]["id"] == doc_id

    assert client.get(f"/documents/{doc_id}/pdf", headers=h).content[:5] == b"%PDF-"
    assert client.get(f"/documents/{doc_id}/pages/1/thumbnail", headers=h).content[:4] == b"\x89PNG"
    assert client.get(f"/documents/{doc_id}/pages/9/thumbnail", headers=h).status_code == 404
    img = client.get(f"/documents/{doc_id}/pages/1/image", params={"width": 600, "highlight": "Adults were randomised 1:1 to drug X"}, headers=h)
    assert img.status_code == 200 and img.content[:4] == b"\x89PNG" and int(img.headers["x-highlight-count"]) >= 1
    assert client.get(f"/documents/{doc_id}/pages/9/image", headers=h).status_code == 404
    assert client.get(f"/documents/{doc_id}/pages/1/image").status_code == 401

    for mode in ("hybrid", "dense", "lexical"):
        s = client.post("/search", headers=h, json={"project_id": pid, "query": "what was the sample size of participants", "mode": mode})
        assert s.status_code == 200, s.text
        hits = s.json()["hits"]
        assert hits, mode
        assert hits[0]["citation"]["page_start"] == 1 and hits[0]["citation"]["document_id"] == doc_id
    hy = client.post("/search", headers=h, json={"project_id": pid, "query": "nausea adverse event", "sections": ["results"]}).json()
    assert hy["hits"] and all(x["citation"]["section"] == "results" for x in hy["hits"])
    assert client.post("/search", headers=h, json={"project_id": pid, "query": "nausea", "chunk_types": ["table"]}).json()["hits"] == []

    n = db.execute(text("select count(*) from chunks where document_id = :d"), {"d": doc_id}).scalar()
    assert n and n > 0
    assert client.delete(f"/documents/{doc_id}", headers=h).status_code == 204
    db.rollback()
    assert db.execute(text("select count(*) from chunks where document_id = :d"), {"d": doc_id}).scalar() == 0
    assert db.execute(text("select count(*) from pages where document_id = :d"), {"d": doc_id}).scalar() == 0


def test_user_isolation(client):
    a = signup(client, f"a-{uuid.uuid4().hex[:8]}@example.com")
    b = signup(client, f"b-{uuid.uuid4().hex[:8]}@example.com")
    pid = new_project(client, a)
    r = upload(client, a, pid, make_pdf("isolation marker zebra")).json()
    doc_id, job_id = r["document"]["id"], r["job"]["id"]
    assert client.get(f"/documents/{doc_id}", headers=b).status_code == 404
    assert client.get(f"/documents/{doc_id}/pdf", headers=b).status_code == 404
    assert client.get(f"/documents/{doc_id}/pages", headers=b).status_code == 404
    assert client.delete(f"/documents/{doc_id}", headers=b).status_code == 404
    assert client.get(f"/jobs/{job_id}", headers=b).status_code == 404
    assert client.get(f"/projects/{pid}", headers=b).status_code == 404
    assert client.get(f"/projects/{pid}/documents", headers=b).status_code == 404
    assert client.post("/search", headers=b, json={"project_id": pid, "query": "zebra"}).status_code == 404
    assert upload(client, b, pid, make_pdf()).status_code == 404
    # b's own project cannot see a's chunks even when filtering by a's document id
    pb = new_project(client, b)
    s = client.post("/search", headers=b, json={"project_id": pb, "query": "zebra", "document_ids": [doc_id]})
    assert s.status_code == 200 and s.json()["hits"] == []
    assert client.get(f"/documents/{doc_id}", headers=a).status_code == 200


def test_quota_and_validation(client):
    h = signup(client, f"q-{uuid.uuid4().hex[:8]}@example.com")
    pid = new_project(client, h)
    s = get_settings()
    old_quota, old_max = s.user_quota_bytes, s.max_file_bytes
    try:
        pdf = make_pdf()
        s.user_quota_bytes = len(pdf) + 10
        assert upload(client, h, pid, pdf).status_code == 202
        r = upload(client, h, pid, make_pdf("another file"))
        assert r.status_code == 413 and r.json()["error"]["code"] == "quota_exceeded"
        s.user_quota_bytes, s.max_file_bytes = old_quota, 100
        assert upload(client, h, pid, pdf).status_code == 413
    finally:
        s.user_quota_bytes, s.max_file_bytes = old_quota, old_max
    r = upload(client, h, pid, b"not a pdf at all")
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_pdf"


def test_ctgov_import_from_fixture(client, monkeypatch):
    monkeypatch.setattr(ctgov, "fetch_study", lambda nct: json.loads(FIXTURE.read_text(encoding="utf-8")))
    h = signup(client, f"c-{uuid.uuid4().hex[:8]}@example.com")
    pid = new_project(client, h)
    r = client.post(f"/projects/{pid}/documents/import/ctgov", headers=h, json={"nct_id": "nct04280705"})
    assert r.status_code == 202, r.text
    doc = client.get(f"/documents/{r.json()['document']['id']}", headers=h).json()
    assert doc["status"] == "ready" and doc["source_type"] == "ctgov" and doc["paginated"] is False
    assert doc["nct_ids"] == ["NCT04280705"]
    again = client.post(f"/projects/{pid}/documents/import/ctgov", headers=h, json={"nct_id": "NCT04280705"}).json()
    assert again["duplicate"] is True
    s = client.post("/search", headers=h, json={"project_id": pid, "query": "median time to recovery remdesivir placebo days"}).json()
    top = s["hits"][0]
    assert top["citation"]["chunk_type"] == "registry" and top["citation"]["paginated"] is False
    assert "page" not in top["citation"]["label"].lower() and "p." not in top["citation"]["label"]
    assert client.post(f"/projects/{pid}/documents/import/ctgov", headers=h, json={"nct_id": "bogus"}).status_code == 422


def test_search_rate_limit(client, monkeypatch):
    h = signup(client, f"r-{uuid.uuid4().hex[:8]}@example.com")
    pid = new_project(client, h)
    monkeypatch.setattr(get_settings(), "rl_search_per_minute", 2)
    for _ in range(2):
        assert client.post("/search", headers=h, json={"project_id": pid, "query": "anything"}).status_code == 200
    r = client.post("/search", headers=h, json={"project_id": pid, "query": "anything"})
    assert r.status_code == 429 and "retry-after" in r.headers


def test_openapi_is_clean(client):
    spec = client.get("/openapi.json").json()
    assert "/search" in spec["paths"] and "/documents/{document_id}/pdf" in spec["paths"]
    assert all(op.get("summary") or op.get("operationId") for p in spec["paths"].values() for op in p.values())


def test_job_marked_failed_for_unparseable_pdf(client):
    h = signup(client, f"f-{uuid.uuid4().hex[:8]}@example.com")
    pid = new_project(client, h)
    r = upload(client, h, pid, b"%PDF-1.4\n%%EOF garbage").json()
    doc = client.get(f"/documents/{r['document']['id']}", headers=h).json()
    assert doc["status"] == "failed" and doc["error"]
    job = client.get(f"/jobs/{r['job']['id']}", headers=h).json()
    assert job["status"] == "failed" and job["error"]
    pytest.importorskip("pymupdf")
