"""Documents -> text -> chunks -> hybrid search: BM25 (exact words, names, codes) fused with embedding similarity
(meaning, so paraphrases match). Embeddings come from a small local model (fastembed, CPU, no API key, no quota);
without it, or with AGENTFORGE_EMBEDDINGS=0, search falls back to BM25 alone."""

import io
import logging
import math
import os
import re
import threading
from array import array
from collections import Counter

MAX_BYTES = 10 * 1024 * 1024
CHUNK_CHARS = 900
OVERLAP_CHARS = 150
_WORD = re.compile(r"[a-z0-9]+")
_STOP = set("a an and are as at be by for from has have how i in is it its of on or that the this to was were what "
            "when where which who will with you your can do does did not no yes we our".split())


class UnsupportedFile(ValueError):
    pass


def extract_text(filename: str, data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise UnsupportedFile(f"file too large (max {MAX_BYTES // 1024 // 1024} MB)")
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(data))
            text = "\n\n".join((p.extract_text() or "") for p in reader.pages)
        except Exception as e:  # corrupt/encrypted PDFs
            raise UnsupportedFile(f"could not read PDF: {type(e).__name__}") from e
        if not text.strip():
            raise UnsupportedFile("PDF has no extractable text (scanned image? OCR is not supported yet)")
        return text
    if name.endswith((".txt", ".md", ".markdown", ".csv", ".json", ".html", ".htm", ".rst")):
        for enc in ("utf-8", "latin-1"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
    raise UnsupportedFile("supported: .pdf, .txt, .md, .csv, .json, .html, .rst")


def chunk(text: str, size: int = CHUNK_CHARS, overlap: int = OVERLAP_CHARS) -> list[str]:
    """Paragraph-aware chunks of ~size chars; long paragraphs are split with overlap."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if p.strip()]
    out, cur = [], ""
    for p in paras:
        while len(p) > size:  # very long paragraph: hard split with overlap
            if cur:
                out.append(cur)
                cur = ""
            out.append(p[:size])
            p = p[size - overlap:]
        if len(cur) + len(p) + 2 <= size:
            cur = f"{cur}\n\n{p}" if cur else p
        else:
            if cur:
                out.append(cur)
            cur = p
    if cur:
        out.append(cur)
    return out


_SUFFIXES = ("ingly", "edly", "ing", "ies", "ied", "es", "ed", "ly", "s")


def stem(w: str) -> str:
    """Light suffix stripping so 'refunds'/'refund', 'shipping'/'ship', 'days'/'day' match.
    Deliberately conservative: words of 3 letters or fewer are left alone."""
    if len(w) <= 3 or w.isdigit():
        return w
    if len(w) == 4:  # short words: only a plain plural 's' (days -> day; not 'bus', 'this', 'less')
        return w[:-1] if w.endswith("s") and not w.endswith(("ss", "us", "is")) else w
    for suf in _SUFFIXES:
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            base = w[: -len(suf)] + ("y" if suf in ("ies", "ied") else "")
            if len(base) >= 4 and base[-1] == base[-2] and base[-1] not in "aeiouls":  # shipp -> ship
                base = base[:-1]
            if suf == "es":  # boxes -> box, matches -> match; but cases -> case, notes -> note
                base = w[:-2] if w.endswith(("sses", "xes", "zes", "ches", "shes")) else w[:-1]
            return base
    return w


def terms(text: str) -> list[str]:
    return [stem(w) for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 1]


def bm25(query: str, docs: list[str], k1: float = 1.5, b: float = 0.75) -> list[float]:
    """Okapi BM25 scores of every doc for the query."""
    q = terms(query)
    if not q or not docs:
        return [0.0] * len(docs)
    toks = [terms(d) for d in docs]
    n = len(docs)
    avgdl = sum(len(t) for t in toks) / n or 1.0
    df = Counter(w for t in toks for w in set(t))
    scores = []
    for t in toks:
        tf = Counter(t)
        s = 0.0
        for w in q:
            if w not in tf:
                continue
            idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
            s += idf * tf[w] * (k1 + 1) / (tf[w] + k1 * (1 - b + b * len(t) / avgdl))
        scores.append(s)
    return scores


# ------------------------------------------------------------------ embeddings
EMBED_MODEL = os.getenv("AGENTFORGE_EMBED_MODEL", "BAAI/bge-small-en-v1.5")
MIN_SIM = float(os.getenv("AGENTFORGE_MIN_SIM", "0.55"))  # below this a passage is unrelated (tuned on bench/)
# fastembed's own default is a temp folder, which is wiped on reboot (and the model re-downloaded)
MODEL_CACHE = os.getenv("AGENTFORGE_MODEL_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "fastembed")
RRF_K = 60  # reciprocal rank fusion constant (the usual default)
log = logging.getLogger("agentforge.knowledge")
_model_lock = threading.Lock()
_model: list = []  # [model] once loaded, [None] if unavailable


def _embedder():
    if os.getenv("AGENTFORGE_EMBEDDINGS", "1") == "0":
        return None
    with _model_lock:
        if not _model:
            try:
                from fastembed import TextEmbedding

                _model.append(TextEmbedding(EMBED_MODEL, cache_dir=MODEL_CACHE))
            except Exception as e:  # not installed, offline on first use, ...: keyword search still works
                log.warning("embeddings unavailable, using keyword search only: %s: %s", type(e).__name__, e)
                _model.append(None)
        return _model[0]


def _unit(v) -> list[float]:
    v = [float(x) for x in v]
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def embed_passages(texts: list[str]) -> list[list[float]] | None:
    """Unit vectors for document chunks, or None when embeddings are unavailable."""
    m = _embedder()
    if m is None or not texts:
        return None
    with _model_lock:
        return [_unit(v) for v in m.passage_embed(texts)]


def embed_query(text: str) -> list[float] | None:
    m = _embedder()
    if m is None:
        return None
    with _model_lock:
        return _unit(next(iter(m.query_embed([text]))))


def pack(vec: list[float]) -> bytes:
    return array("f", vec).tobytes()


def unpack(data: bytes) -> list[float]:
    a = array("f")
    a.frombytes(data)
    return a.tolist()


def attach_vectors(chunks: list[dict]) -> list[dict]:
    """Add a "vec" to chunks that lack one (exported agents embed their knowledge once at startup)."""
    todo = [c for c in chunks if c.get("vec") is None]
    vecs = embed_passages([c["text"] for c in todo]) if todo else None
    for c, v in zip(todo, vecs or []):
        c["vec"] = v
    return chunks


def search(query: str, chunks: list[dict], top_k: int = 4, qvec: list[float] | None = None) -> list[dict]:
    """chunks: [{"text", "document", "idx", optional "vec"}]. Returns up to top_k relevant chunks, best first.

    Keyword ranking (BM25 score > 0) and meaning ranking (cosine >= MIN_SIM) are merged with reciprocal rank fusion,
    so a chunk found by both ranks highest and a chunk found by either one can still be returned. Without vectors
    this is plain BM25."""
    scores = bm25(query, [c["text"] for c in chunks])
    lex = [i for s, i in sorted(zip(scores, range(len(chunks))), key=lambda x: (-x[0], x[1])) if s > 0]
    sims: dict[int, float] = {}
    if any(c.get("vec") is not None for c in chunks):
        qvec = qvec if qvec is not None else embed_query(query)
        if qvec is not None:
            sims = {i: sum(a * b for a, b in zip(qvec, c["vec"])) for i, c in enumerate(chunks) if c.get("vec") is not None}
    if not sims:
        return [{**_public(chunks[i]), "score": round(scores[i], 3)} for i in lex[:top_k]]
    sem = [i for i in sorted(sims, key=lambda i: (-sims[i], i)) if sims[i] >= MIN_SIM]
    fused: dict[int, float] = {}
    for ranking in (lex, sem):
        for rank, i in enumerate(ranking):
            fused[i] = fused.get(i, 0.0) + 1.0 / (RRF_K + rank + 1)
    best = sorted(fused, key=lambda i: (-fused[i], i))[:top_k]
    return [{**_public(chunks[i]), "score": round(fused[i] * 100, 3), "bm25": round(scores[i], 3),
             "similarity": round(sims.get(i, 0.0), 3)} for i in best]


def _public(c: dict) -> dict:
    return {k: v for k, v in c.items() if k != "vec"}
