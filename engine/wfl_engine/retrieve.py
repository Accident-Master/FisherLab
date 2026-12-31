"""Read-only retrieval over the local historical Weibo corpus.

The corpus lives in the *original* project, which this engine may only read::

    $FISHERLAB_CORPUS (optional local corpus)
        weibo_memory.index        FAISS index (328,544 vectors)
        weibo_memory_meta.pkl     metadata rows (same length, same order)

Design rules enforced here:

* **lazy**: nothing is opened until the first ``retrieve`` call, and heavy
  models are never imported at engine import time;
* **no automatic download**: ``HF_HUB_OFFLINE``/``TRANSFORMERS_OFFLINE`` are
  forced before sentence-transformers is imported, so a missing model is a
  clean ``NO_RESOURCE`` instead of a silent fetch;
* **no fabrication**: if the metadata or the embedding model is unavailable,
  the caller gets ``NO_RESOURCE`` with the concrete reason.  This module never
  invents passages and never reports an accuracy figure;
* **index integrity**: negative, out-of-range or unmapped ids are dropped and
  counted; ``as_of`` truncates on the *document date* so future records cannot
  leak backwards;
* **provenance**: every item keeps id, text, account, date, url, score, source.

Backends
--------

``keyword``
    Pure pandas.  Needs only ``pandas`` and ``weibo_memory_meta.pkl`` -- no
    faiss, no embedding model, no network.  Character-bigram overlap scoring.
``faiss``
    FAISS + ``BAAI/bge-small-zh-v1.5`` (the model the corpus was built with).
``hybrid``
    Normalised score fusion of the two.
``auto`` (default)
    ``faiss`` when the vector stack and the index are present, otherwise the
    ``keyword`` baseline with an explicit warning.  The reply always reports
    the backend that actually ran (``backend``) next to the one requested
    (``requested_backend``).

The backend may be given as ``payload.backend`` or inside
``payload.filters.backend``; the former wins if both are present, and the
control key is never treated as a filter.
"""

from __future__ import annotations

import importlib.util
import math
import os
import pickle
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .domain import bad_request, no_resource, num, out_of_range

#: Read-only corpus location (original project).  Overridable for tests.
DEFAULT_DATA_DIR = (
    os.environ.get("FISHERLAB_CORPUS", os.path.join(os.path.expanduser("~"), ".fisherlab", "data"))
)
INDEX_NAME = "weibo_memory.index"
META_NAME = "weibo_memory_meta.pkl"
EMBED_MODEL = "BAAI/bge-small-zh-v1.5"

BACKENDS = ("auto", "faiss", "keyword", "hybrid")
DEFAULT_BACKEND = "auto"

#: Control key that may appear inside ``filters``; never a filter predicate.
CONTROL_FILTER_KEYS = ("backend",)

#: Upper bound on how many keyword candidates get an exact score.
KEYWORD_CANDIDATE_CAP = 50000

#: Reciprocal Rank Fusion constant for the ``hybrid`` backend (Cormack et al.
#: 2009 use 60).  Hybrid score = sum over rankers of 1 / (RRF_K + rank).
RRF_K = 60
HYBRID_FUSION = "rrf"

_FRAME_CACHE: Dict[str, Any] = {}
_TERM_MASKS: Dict[Tuple[str, str], Any] = {}


# --------------------------------------------------------------------------
# resource discovery
# --------------------------------------------------------------------------


def data_dir() -> str:
    return os.environ.get("WFL_CORPUS_DIR", DEFAULT_DATA_DIR)


def _paths() -> Tuple[str, str]:
    d = data_dir()
    return os.path.join(d, INDEX_NAME), os.path.join(d, META_NAME)


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _pandas_available() -> bool:
    return _has_module("pandas")


def vector_ready() -> bool:
    """True when a faiss search could actually run (no import, no loading)."""
    index_path, _ = _paths()
    return (
        _has_module("faiss")
        and _has_module("sentence_transformers")
        and _has_module("numpy")
        and os.path.isfile(index_path)
    )


def keyword_ready() -> bool:
    _, meta_path = _paths()
    return _pandas_available() and os.path.isfile(meta_path)


def resource_status() -> Dict[str, Any]:
    """Non-fatal description of what retrieval could use right now."""
    index_path, meta_path = _paths()
    vec = vector_ready()
    kw = keyword_ready()
    return {
        "corpus_dir": data_dir(),
        "index_present": os.path.isfile(index_path),
        "metadata_present": os.path.isfile(meta_path),
        "pandas_available": _pandas_available(),
        "faiss_available": _has_module("faiss"),
        "sentence_transformers_available": _has_module("sentence_transformers"),
        "keyword_available": kw,
        "vector_available": vec,
        "recommended_backend": "faiss" if vec else ("keyword" if kw else None),
        "embedding_model": EMBED_MODEL,
        "offline_only": True,
    }


# --------------------------------------------------------------------------
# corpus metadata (pandas)
# --------------------------------------------------------------------------

_META_COLUMNS = {
    "text": ("内容", "content", "text"),
    "account": ("账号名字", "account", "author"),
    "url": ("博文链接", "url", "link"),
    "date": ("发布时间", "date", "time", "publish_time"),
    "reposts": ("转发数", "reposts"),
    "likes": ("点赞数", "likes"),
    "comments": ("评论数", "comments"),
}


def _pick_column(frame: Any, names: Tuple[str, ...]) -> Optional[str]:
    cols = list(frame.columns)
    for n in names:
        if n in cols:
            return n
    return None


def _load_frame() -> Any:
    """Load and normalise the metadata DataFrame; cached per path."""
    _, meta_path = _paths()
    key = "frame:" + meta_path
    if key in _FRAME_CACHE:
        return _FRAME_CACHE[key]
    if not os.path.isfile(meta_path):
        raise no_resource(
            f"historical corpus metadata not found at {meta_path!r}; "
            "retrieval is unavailable in this environment"
        )
    if not _pandas_available():
        raise no_resource(
            "the corpus metadata is a pickled pandas DataFrame and pandas is "
            "not installed in this interpreter; install pandas to use the "
            "keyword backend (faiss/sentence-transformers are not needed)"
        )
    import pandas as pd  # type: ignore

    try:
        with open(meta_path, "rb") as fh:
            raw = pickle.load(fh)
        if not isinstance(raw, pd.DataFrame):
            raw = pd.DataFrame(raw)
    except Exception as exc:  # noqa: BLE001 - surfaced as a clean error
        raise no_resource(f"could not read corpus metadata: {type(exc).__name__}: {exc}")

    frame = pd.DataFrame(index=raw.index)
    col_text = _pick_column(raw, _META_COLUMNS["text"])
    if col_text is None:
        raise no_resource(
            f"unexpected metadata layout: no text column among {_META_COLUMNS['text']!r}"
        )
    frame["_text"] = raw[col_text].astype("string").fillna("").astype(str)
    col_acc = _pick_column(raw, _META_COLUMNS["account"])
    frame["_account"] = raw[col_acc].astype("string").fillna("").astype(str) if col_acc else ""
    col_url = _pick_column(raw, _META_COLUMNS["url"])
    frame["_url"] = raw[col_url].astype("string").fillna("").astype(str) if col_url else ""
    col_date = _pick_column(raw, _META_COLUMNS["date"])
    if col_date:
        parsed = pd.to_datetime(raw[col_date], errors="coerce")
        frame["_date"] = parsed.dt.strftime("%Y-%m-%d")
    else:
        frame["_date"] = None
    for short in ("reposts", "likes", "comments"):
        col = _pick_column(raw, _META_COLUMNS[short])
        frame["_" + short] = pd.to_numeric(raw[col], errors="coerce") if col else float("nan")
    frame["_pos"] = range(len(frame))
    _FRAME_CACHE[key] = frame
    return frame


def _row_to_item(idx: int, frame: Any) -> Optional[Dict[str, Any]]:
    """Normalise one row to the public item shape (without score/source)."""
    if idx < 0 or idx >= len(frame):
        return None
    row = frame.iloc[idx]
    text = str(row["_text"]).strip()
    if not text:
        return None
    date = row["_date"]
    if date is None or (isinstance(date, float) and date != date):
        date_out: Optional[str] = None
    else:
        date_out = str(date)

    def _n(v: Any) -> Optional[float]:
        try:
            if v != v:  # NaN
                return None
        except Exception:  # noqa: BLE001
            return None
        return num(v)

    return {
        "id": f"wb-{idx:06d}",
        "text": text,
        "account": str(row["_account"]),
        "date": date_out,
        "url": str(row["_url"]),
        # Historical reposts/likes/comments are engagement counters of the
        # *original* post.  They are carried separately and must never be read
        # as if they were the reactions produced in this simulation.
        "engagement": {
            "reposts": _n(row["_reposts"]),
            "likes": _n(row["_likes"]),
            "comments": _n(row["_comments"]),
        },
    }


# --------------------------------------------------------------------------
# vector backend
# --------------------------------------------------------------------------


def _load_faiss() -> Tuple[Any, Any]:
    index_path, _ = _paths()
    cache_key = "faiss:" + index_path
    if cache_key in _FRAME_CACHE:
        entry = _FRAME_CACHE[cache_key]
        return entry[0], entry[1]
    if not _has_module("faiss"):
        raise no_resource(
            "faiss is not installed, so the vector backend is unavailable; "
            "use backend='keyword' (needs only pandas) or backend='auto'"
        )
    if not _has_module("sentence_transformers"):
        raise no_resource(
            "sentence-transformers is not installed, so the vector backend is "
            "unavailable; use backend='keyword' or backend='auto'"
        )
    if not os.path.isfile(index_path):
        raise no_resource(
            f"FAISS index not found at {index_path!r}; use backend='keyword' "
            "for the metadata-only baseline"
        )
    # Never reach the network from the engine: a missing model is an error.
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    try:
        import faiss  # type: ignore
        from sentence_transformers import SentenceTransformer  # type: ignore

        index = faiss.read_index(index_path)
        model = SentenceTransformer(EMBED_MODEL, device="cpu")
    except Exception as exc:  # noqa: BLE001
        raise no_resource(
            "could not load the local vector backend "
            f"({type(exc).__name__}: {exc}); no download was attempted"
        )
    _FRAME_CACHE[cache_key] = (index, model)
    return index, model


def _faiss_search(query: str, k: int) -> List[Tuple[int, float]]:
    index, model = _load_faiss()
    import numpy as np  # type: ignore

    vec = model.encode([query], normalize_embeddings=True)
    vec = np.asarray(vec, dtype="float32")
    scores, ids = index.search(vec, k)
    out: List[Tuple[int, float]] = []
    for i, s in zip(ids[0].tolist(), scores[0].tolist()):
        out.append((int(i), float(s)))
    return out


# --------------------------------------------------------------------------
# keyword baseline (pandas only)
# --------------------------------------------------------------------------

_TOKEN = re.compile(r"[\u4e00-\u9fff]+|[A-Za-z0-9]+")


def _tokens(text: str) -> List[str]:
    out: List[str] = []
    for chunk in _TOKEN.findall(text or ""):
        if chunk and "\u4e00" <= chunk[0] <= "\u9fff":
            # Chinese has no spaces: use overlapping bigrams so that a query
            # word matches inside a longer run of characters.
            if len(chunk) == 1:
                out.append(chunk)
            else:
                out.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))
        else:
            out.append(chunk.lower())
    return out


def _filter_mask(frame: Any, cutoff: Optional[str], filters: Optional[Dict[str, Any]]) -> Any:
    """Boolean mask of rows that pass as_of and the declarative filters."""
    mask = frame["_date"].notna()
    if cutoff:
        mask = mask & (frame["_date"] <= cutoff)
    if filters:
        for key, want in filters.items():
            if key in CONTROL_FILTER_KEYS or want is None:
                continue
            if key == "account":
                mask = mask & (frame["_account"] == str(want))
            elif key == "account_contains":
                mask = mask & frame["_account"].str.contains(str(want), regex=False)
            elif key == "date_from":
                mask = mask & frame["_date"].notna() & (frame["_date"] >= str(want))
            elif key == "date_to":
                mask = mask & frame["_date"].notna() & (frame["_date"] <= str(want))
            else:
                raise bad_request(
                    f"unknown filter {key!r}; supported: account, account_contains, "
                    "date_from, date_to (and control key 'backend')"
                )
    return mask


def _term_mask(frame: Any, key: str, term: str) -> Any:
    ck = (key, term)
    m = _TERM_MASKS.get(ck)
    if m is None:
        m = frame["_text"].str.contains(term, regex=False)
        _TERM_MASKS[ck] = m
    return m


def _keyword_search(
    query: str,
    k: int,
    as_of: Optional[str],
    filters: Optional[Dict[str, Any]] = None,
) -> List[Tuple[int, float]]:
    """Bigram keyword search using pandas vectorised string matching.

    Each distinct query bigram is weighted by its corpus IDF
    ``log(1 + N / (1 + df))`` so generic bigrams (e.g. "安全" in a safety-heavy
    corpus) count for less than rare ones.  Score = weighted overlap /
    sqrt(number of distinct bigrams in the post), so long posts do not
    dominate.  Ties break by ascending row index (deterministic).
    """
    frame = _load_frame()
    terms = sorted(set(_tokens(query)))
    if not terms:
        return []
    key = data_dir() + "|" + META_NAME
    import numpy as np  # type: ignore

    n_docs = int(len(frame))
    overlap = None
    weighted = None
    for term in terms:
        arr = _term_mask(frame, key, term).to_numpy()
        df = int(arr.sum())
        if df == 0:
            continue
        idf = float(math.log(1.0 + n_docs / (1.0 + df)))
        ov = arr.astype("int16")
        w = arr.astype("float32") * idf
        overlap = ov if overlap is None else overlap + ov
        weighted = w if weighted is None else weighted + w
    if overlap is None or weighted is None:
        return []
    mask = (overlap > 0) & _filter_mask(frame, as_of, filters)
    cand_pos = mask.to_numpy().nonzero()[0]
    if cand_pos.size == 0:
        return []
    wv = weighted[cand_pos]
    if cand_pos.size > KEYWORD_CANDIDATE_CAP:
        order = np.lexsort((cand_pos, -wv))[:KEYWORD_CANDIDATE_CAP]
        cand_pos = cand_pos[order]
        wv = wv[order]
    texts = frame["_text"].to_numpy()
    hits: List[Tuple[int, float]] = []
    for pos, o in zip(cand_pos.tolist(), wv.tolist()):
        doc = set(_tokens(texts[pos]))
        if not doc:
            continue
        hits.append((int(pos), float(o) / (len(doc) ** 0.5)))
    hits.sort(key=lambda t: (-t[1], t[0]))
    return hits[:k]


def rrf_fuse(
    ranked_lists: Iterable[List[Tuple[int, float]]], rrf_k: int = RRF_K
) -> List[Tuple[int, float]]:
    """Reciprocal Rank Fusion of several ranked id lists (deterministic).

    ``score(d) = sum_r 1 / (rrf_k + rank_r(d))`` where ranks are 1-based.
    Ties break by ascending row index.
    """
    fused: Dict[int, float] = {}
    for hits in ranked_lists:
        for rank, (idx, _score) in enumerate(hits, start=1):
            fused[idx] = fused.get(idx, 0.0) + 1.0 / (rrf_k + rank)
    return sorted(fused.items(), key=lambda t: (-t[1], t[0]))


# --------------------------------------------------------------------------
# backend resolution
# --------------------------------------------------------------------------


def resolve_backend(
    requested: Optional[str],
    filters: Optional[Dict[str, Any]] = None,
) -> Tuple[str, List[str]]:
    """Decide which backend will actually run, with explicit degradation notes.

    ``requested`` (payload.backend) wins over ``filters.backend``; absent both
    means ``auto``.  Returns ``(actual_backend, warnings)``.
    """
    f = filters or {}
    explicit = requested if requested not in (None, "") else f.get("backend")
    if explicit in (None, ""):
        explicit = DEFAULT_BACKEND
    if not isinstance(explicit, str) or explicit not in BACKENDS:
        raise bad_request(f"backend must be one of {list(BACKENDS)}, got {explicit!r}")

    warnings: List[str] = []
    if explicit == "keyword":
        return "keyword", warnings
    if explicit == "faiss":
        return "faiss", warnings
    if explicit == "hybrid":
        if vector_ready():
            return "hybrid", warnings
        warnings.append(
            "backend='hybrid' was requested but the vector stack (faiss + "
            "sentence-transformers + index) is unavailable; degraded to the "
            "keyword baseline (backend='keyword'), so these are not embedding "
            "similarities"
        )
        return "keyword", warnings
    # auto
    if vector_ready():
        return "faiss", warnings
    if keyword_ready():
        warnings.append(
            "backend='auto' degraded to the keyword baseline because faiss / "
            "sentence-transformers / the FAISS index are unavailable here; "
            "results are bigram-overlap matches, not embedding similarities"
        )
        return "keyword", warnings
    # Nothing is ready: let the specific loader raise a precise NO_RESOURCE.
    return "faiss", warnings


# --------------------------------------------------------------------------
# public entry point
# --------------------------------------------------------------------------


def _validate(
    query: Any,
    k: Any,
    as_of: Any,
    backend: Any,
    filters: Any = None,
) -> Tuple[str, int, Optional[str], str]:
    if not isinstance(query, str) or not query.strip():
        raise bad_request("query must be a non-empty string")
    if isinstance(k, bool) or not isinstance(k, int):
        raise bad_request("k must be an integer")
    if k < 1:
        raise out_of_range("k must be >= 1")
    if k > 100:
        raise out_of_range("k must be <= 100")
    if as_of is not None:
        if not isinstance(as_of, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", as_of):
            raise bad_request("as_of must be an ISO date string (YYYY-MM-DD) or null")
    if filters is not None and not isinstance(filters, dict):
        raise bad_request("filters must be a JSON object or null")
    if backend is not None and not isinstance(backend, str):
        raise bad_request("backend must be a string or null")
    b = backend if backend not in (None, "") else ((filters or {}).get("backend") or DEFAULT_BACKEND)
    if b not in BACKENDS:
        raise bad_request(f"backend must be one of {list(BACKENDS)}, got {b!r}")
    return query.strip(), k, as_of, b


def retrieve(
    query: Any,
    k: Any = 5,
    as_of: Any = None,
    filters: Optional[Dict[str, Any]] = None,
    backend: Any = None,
) -> Dict[str, Any]:
    """Search the historical corpus; read-only and provenance preserving."""
    q, kk, cutoff, requested = _validate(query, k, as_of, backend, filters)
    filters = dict(filters or {})
    # The control key is not a predicate.
    for ck in CONTROL_FILTER_KEYS:
        filters.pop(ck, None)
    actual, warnings = resolve_backend(requested, None)
    frame = _load_frame()

    needs_pool = bool(cutoff or filters)
    pool = min(max(kk * 20, 60), 500) if needs_pool else kk

    raw: List[Tuple[int, float]] = []
    if actual in ("faiss", "hybrid"):
        try:
            # For hybrid, RRF only needs the *rank order* from each ranker, so
            # fetch a deeper candidate pool than for plain faiss.
            raw = _faiss_search(q, min(max(pool * 4, kk * 4) if actual == "hybrid" else pool, 1000))
        except Exception as exc:  # noqa: BLE001
            if actual == "faiss":
                raise
            warnings.append(
                f"vector backend unavailable ({type(exc).__name__}); the keyword "
                "baseline was used instead, so do not read these as embedding "
                "similarities"
            )
            actual = "keyword"
            raw = []
        if raw:
            mask = _filter_mask(frame, cutoff, None)
            keep = set(mask.to_numpy().nonzero()[0].tolist())
            raw = [(idx, s) for idx, s in raw if idx in keep]

    if actual == "keyword":
        raw = _keyword_search(q, kk, cutoff, filters)
    elif actual == "hybrid":
        # Reciprocal Rank Fusion of the vector ranking and the keyword ranking
        # (rank positions only; the two raw score scales never need alignment).
        kw = _keyword_search(q, max(kk * 4, 40), cutoff, filters)
        raw = rrf_fuse([raw, kw], RRF_K)

    items: List[Dict[str, Any]] = []
    dropped = 0
    for idx, score in raw:
        item = _row_to_item(idx, frame)
        if item is None:  # negative / out-of-range / empty text
            dropped += 1
            continue
        if cutoff and (item["date"] is None or item["date"] > cutoff):
            dropped += 1
            continue
        if filters and not _passes_filters(item, filters):
            continue
        item["score"] = round(float(score), 6)
        item["source"] = f"weibo_memory:{actual}"
        items.append(item)
        if len(items) >= kk:
            break

    if dropped:
        warnings.append(
            f"{dropped} candidate row(s) were dropped: negative id, out of range, "
            "unknown date, or later than as_of"
        )
    if not items:
        warnings.append(
            "no passages matched; this says nothing about whether the corpus "
            "supports the claim"
        )
    warnings.append(
        "historical repost/like/comment counters describe the original posts and "
        "are not simulated comments"
    )
    warnings.append(
        "no ground-truth relevance labels are available for this corpus, so no "
        "accuracy figure is reported"
    )

    return {
        "items": items,
        "query": q,
        "k": kk,
        "as_of": cutoff,
        "backend": actual,
        "requested_backend": requested,
        "fusion": HYBRID_FUSION if actual == "hybrid" else None,
        "corpus_n": len(frame),
        "warnings": warnings,
    }


def _passes_filters(item: Dict[str, Any], filters: Dict[str, Any]) -> bool:
    for key, want in filters.items():
        if key in CONTROL_FILTER_KEYS or want is None:
            continue
        if key == "account":
            if want and item["account"] != str(want):
                return False
        elif key == "account_contains":
            if want and str(want) not in item["account"]:
                return False
        elif key == "date_from":
            if not item["date"] or item["date"] < str(want):
                return False
        elif key == "date_to":
            if not item["date"] or item["date"] > str(want):
                return False
        else:
            raise bad_request(
                f"unknown filter {key!r}; supported: account, account_contains, "
                "date_from, date_to (and control key 'backend')"
            )
    return True
