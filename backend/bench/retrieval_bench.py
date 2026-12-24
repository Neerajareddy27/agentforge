"""Retrieval benchmark: keyword (BM25) vs meaning (embeddings) vs hybrid search on a small help-center corpus.

    cd backend && python -m bench.retrieval_bench

Questions are labelled: "keyword" questions reuse the documents' words, "paraphrase" questions ask the same kind of
thing in other words, "off_topic" questions have no answer (a good search returns nothing for them).
A question is a hit when a returned chunk contains its anchor phrase. Deterministic: no LLM is called."""

import json
import os
from pathlib import Path

from app import knowledge as k

HERE = Path(__file__).parent


def load():
    chunks = [{"text": t, "document": f.name, "idx": i}
              for f in sorted((HERE / "corpus").glob("*.md")) for i, t in enumerate(k.chunk(f.read_text()))]
    qs = [json.loads(line) for line in (HERE / "questions.jsonl").read_text().splitlines() if line.strip()]
    return chunks, qs


def evaluate(chunks, qs, mode: str, top_k: int = 4) -> dict:
    vecs = k.embed_passages([c["text"] for c in chunks]) if mode != "keyword" else None
    rows = []
    for q in qs:
        if mode == "keyword":
            hits = k.search(q["q"], chunks, top_k)
        else:
            cs = [{**c, "vec": v} for c, v in zip(chunks, vecs)]
            qv = k.embed_query(q["q"])
            if mode == "meaning":  # embeddings only: rank by similarity, same threshold as hybrid
                sims = sorted(((sum(a * b for a, b in zip(qv, c["vec"])), i) for i, c in enumerate(cs)), reverse=True)
                hits = [cs[i] for s, i in sims if s >= k.MIN_SIM][:top_k]
            else:
                hits = k.search(q["q"], cs, top_k, qvec=qv)
        rank = next((r for r, h in enumerate(hits, 1) if q["anchor"] and q["anchor"] in h["text"]), None)
        rows.append({**q, "rank": rank, "n": len(hits)})
    out = {}
    for kind in ("keyword", "paraphrase"):
        rs = [r for r in rows if r["kind"] == kind]
        out[kind] = {"n": len(rs), "hit@1": sum(r["rank"] == 1 for r in rs), f"hit@{top_k}": sum(r["rank"] is not None for r in rs),
                     "mrr": round(sum(1 / r["rank"] for r in rs if r["rank"]) / len(rs), 3),
                     "misses": [r["q"] for r in rs if r["rank"] is None]}
    off = [r for r in rows if r["kind"] == "off_topic"]
    out["off_topic"] = {"n": len(off), "returned_nothing": sum(r["n"] == 0 for r in off),
                        "avg_passages": round(sum(r["n"] for r in off) / len(off), 2)}
    return out


if __name__ == "__main__":
    chunks, qs = load()
    print(f"{len(chunks)} chunks, {len(qs)} questions, model {k.EMBED_MODEL}, MIN_SIM {k.MIN_SIM}\n")
    for mode in ("keyword", "meaning", "hybrid"):
        r = evaluate(chunks, qs, mode)
        print(f"== {mode}")
        for kind in ("keyword", "paraphrase"):
            x = r[kind]
            print(f"  {kind:<11} hit@1 {x['hit@1']:>2}/{x['n']}  hit@4 {x['hit@4']:>2}/{x['n']}  MRR {x['mrr']}")
            for m in x["misses"]:
                print(f"      miss: {m}")
        o = r["off_topic"]
        print(f"  off-topic   returned nothing for {o['returned_nothing']}/{o['n']} (avg {o['avg_passages']} passages)")
    if os.getenv("BENCH_SIMS"):  # threshold tuning: best similarity per question
        vecs = k.embed_passages([c["text"] for c in chunks])
        for q in qs:
            qv = k.embed_query(q["q"])
            print(q["kind"][:5], round(max(sum(a * b for a, b in zip(qv, v)) for v in vecs), 3), q["q"][:60])
