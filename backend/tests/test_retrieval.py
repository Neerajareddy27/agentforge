"""Hybrid retrieval: keyword (BM25) + meaning (embeddings). A tiny fake embedding model stands in for the real one,
so these tests are fast, offline and deterministic; bench/retrieval_bench.py measures the real model."""

import io
import json
import zipfile

import pytest
from conftest import SPEC, signup
from sqlalchemy import func, select

from app import knowledge, models
from app.db import SessionLocal

# each "concept" is one dimension; words that mean the same thing share it
CONCEPTS = [{"refund", "refunds", "money", "back", "reimburse"}, {"ship", "shipping", "delivery", "deliver", "arrive"},
            {"student", "students", "college", "school", "university"}, {"weather", "rain", "sunny"}]


def fake_vec(text: str) -> list[float]:
    words = set(knowledge._WORD.findall(text.lower()))
    v = [float(len(words & c)) for c in CONCEPTS] + [0.1]  # small shared component, like real models have
    return knowledge._unit(v)


@pytest.fixture()
def fake_model(monkeypatch):
    calls = []

    def passages(texts):
        calls.append(len(texts))
        return [fake_vec(t) for t in texts]

    monkeypatch.setattr(knowledge, "embed_passages", passages)
    monkeypatch.setattr(knowledge, "embed_query", fake_vec)
    return calls


CHUNKS = [{"text": "Refunds are issued within 30 days of purchase.", "document": "refunds.md", "idx": 0},
          {"text": "Orders ship from our warehouse; delivery takes 5-8 business days.", "document": "shipping.md", "idx": 0},
          {"text": "Students get 50% off with a valid school email.", "document": "discounts.md", "idx": 0}]


def with_vecs(chunks):
    return [{**c, "vec": fake_vec(c["text"])} for c in chunks]


def test_meaning_search_finds_a_paraphrase_that_keyword_search_misses(fake_model):
    q = "Is there a cheaper price for people in college?"  # no word in common with the discounts chunk
    assert knowledge.search(q, CHUNKS) == []  # BM25 alone: nothing
    hits = knowledge.search(q, with_vecs(CHUNKS))
    assert hits[0]["document"] == "discounts.md"
    assert "vec" not in hits[0] and hits[0]["similarity"] >= knowledge.MIN_SIM


def test_exact_words_still_rank_first_and_unrelated_questions_return_nothing(fake_model):
    hits = knowledge.search("when do refunds arrive", with_vecs(CHUNKS), top_k=2)
    assert hits[0]["document"] == "refunds.md" and hits[0]["bm25"] > 0
    assert knowledge.search("will it rain tomorrow", with_vecs(CHUNKS)) == []


def test_without_an_embedding_model_search_is_plain_bm25(monkeypatch):
    monkeypatch.setattr(knowledge, "embed_query", lambda q: None)
    hits = knowledge.search("refunds", with_vecs(CHUNKS))
    assert [h["document"] for h in hits] == ["refunds.md"] and "similarity" not in hits[0]


def test_vectors_are_stored_on_upload_backfilled_and_deleted_with_the_document(client, fake_model):
    ana = signup(client)
    aid = client.post("/api/agents", headers=ana, json={"name": "s", "spec": SPEC}).json()["id"]
    body = "\n\n".join(c["text"] for c in CHUNKS).encode()
    doc = client.post(f"/api/agents/{aid}/documents", headers=ana, files={"file": ("p.md", body, "text/markdown")}).json()
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(models.ChunkEmbedding)) == doc["n_chunks"]
        db.query(models.ChunkEmbedding).delete()  # as if uploaded before embeddings existed
        db.commit()
    hits = client.get(f"/api/agents/{aid}/search", headers=ana, params={"q": "college discount"}).json()
    assert hits and hits[0]["document"] == "p.md" and "vec" not in hits[0]
    with SessionLocal() as db:  # backfilled once, then reused
        assert db.scalar(select(func.count()).select_from(models.ChunkEmbedding)) == doc["n_chunks"]
    n_calls = len(fake_model)
    client.get(f"/api/agents/{aid}/search", headers=ana, params={"q": "refund"})
    assert len(fake_model) == n_calls
    assert client.delete(f"/api/agents/{aid}/documents/{doc['id']}", headers=ana).status_code == 204
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(models.ChunkEmbedding)) == 0


def test_vectors_from_another_model_are_recomputed(client, fake_model, monkeypatch):
    ana = signup(client)
    aid = client.post("/api/agents", headers=ana, json={"name": "s", "spec": SPEC}).json()["id"]
    client.post(f"/api/agents/{aid}/documents", headers=ana, files={"file": ("p.md", b"Refunds within 30 days.", "text/markdown")})
    monkeypatch.setattr(knowledge, "EMBED_MODEL", "another/model")
    client.get(f"/api/agents/{aid}/search", headers=ana, params={"q": "refund"})
    with SessionLocal() as db:
        assert {e.model for e in db.scalars(select(models.ChunkEmbedding))} == {"another/model"}


def test_exported_agent_embeds_its_documents(client, fake_model):
    ana = signup(client)
    aid = client.post("/api/agents", headers=ana, json={"name": "s", "spec": SPEC}).json()["id"]
    client.post(f"/api/agents/{aid}/documents", headers=ana, files={"file": ("p.md", b"Refunds within 30 days.", "text/markdown")})
    r = client.get(f"/api/agents/{aid}/export", headers=ana)
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    req = z.read(next(n for n in names if n.endswith("requirements.txt"))).decode()
    init = z.read(next(n for n in names if n.endswith("agent/__init__.py"))).decode()
    kb = json.loads(z.read(next(n for n in names if n.endswith("knowledge.json"))))
    assert "fastembed" in req and "attach_vectors" in init
    assert "vec" not in kb[0]  # vectors are rebuilt at startup, not shipped


def test_attach_vectors_fills_only_missing_vectors(fake_model):
    chunks = [{**CHUNKS[0], "vec": [1.0]}, dict(CHUNKS[1])]
    knowledge.attach_vectors(chunks)
    assert chunks[0]["vec"] == [1.0] and len(chunks[1]["vec"]) == len(CONCEPTS) + 1 and fake_model == [1]
