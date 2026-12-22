"""Documents -> text -> chunks -> BM25 search. Lexical retrieval needs no embedding API, is deterministic
(so tests and evals are reproducible) and works offline; embeddings can be layered on later."""

import io
import math
import re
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


def search(query: str, chunks: list[dict], top_k: int = 4) -> list[dict]:
    """chunks: [{"text", "document", "idx"}]. Returns the top_k with score > 0, best first."""
    scores = bm25(query, [c["text"] for c in chunks])
    ranked = sorted(zip(scores, range(len(chunks))), key=lambda x: (-x[0], x[1]))
    return [{**chunks[i], "score": round(s, 3)} for s, i in ranked[:top_k] if s > 0]
