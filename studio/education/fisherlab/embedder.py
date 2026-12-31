"""Local offline Chinese embedding engine (BAAI/bge-small-zh-v1.5 ONNX + NumPy).

Design invariants:
- Zero runtime network downloads (fails closed to graceful lexical fallback if missing).
- Zero PyTorch / ChromaDB dependency (Python 3.10 + onnxruntime + tokenizers + numpy).
- Returns L2-normalized float32 vectors (512-dim for bge-small-zh-v1.5) suitable for
  exact cosine similarity inside SQLite BLOB storage.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Iterable, List, Optional

import numpy as np

DEFAULT_QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
DEFAULT_MAX_LEN = 512


def _candidate_model_dirs() -> List[Path]:
    out: List[Path] = []
    env_dir = os.getenv("FISHERLAB_EMBED_MODEL_DIR", "").strip()
    if env_dir:
        out.append(Path(env_dir))
    here = Path(__file__).resolve()
    # Model files are supplied separately in the project directory.
    for idx in (3,):
        if len(here.parents) > idx:
            out.append(here.parents[idx] / "models" / "bge-small-zh-v1.5")
    return out


def resolve_model_dir(model_dir: str | Path | None = None) -> Optional[Path]:
    if model_dir is not None:
        p = Path(model_dir)
        return p if (p / "model.onnx").is_file() and (p / "tokenizer.json").is_file() else None
    for cand in _candidate_model_dirs():
        if (cand / "model.onnx").is_file() and (cand / "tokenizer.json").is_file():
            return cand
    return None


class LocalOnnxEmbedder:
    """Thread-safe lazy CPU ONNX embedder for bundled Chinese BGE models."""

    def __init__(self, model_dir: str | Path | None = None) -> None:
        self._explicit_dir = model_dir
        self._lock = threading.Lock()
        self._loaded = False
        self._available = False
        self._error = ""
        self._session = None
        self._tokenizer = None
        self._input_names: set[str] = set()
        self.model_dir: Optional[Path] = None
        self.model_id: str = "unavailable"
        self.dim: int = 0
        self.pooling: str = "cls"
        self.query_prefix: str = DEFAULT_QUERY_PREFIX
        self.max_length: int = DEFAULT_MAX_LEN

    def _ensure_loaded(self) -> bool:
        if self._loaded:
            return self._available
        with self._lock:
            if self._loaded:
                return self._available
            self._loaded = True
            if os.getenv("FISHERLAB_DISABLE_LOCAL_EMBED") == "1":
                self._error = "disabled_by_env"
                return False
            p = resolve_model_dir(self._explicit_dir)
            if p is None:
                self._error = "model_files_not_found"
                return False
            try:
                import onnxruntime as ort
                from tokenizers import Tokenizer
            except ImportError as exc:
                self._error = f"missing_runtime:{exc.name or exc}"
                return False
            try:
                meta_path = p / "manifest.json"
                if meta_path.is_file():
                    meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
                    self.model_id = str(meta.get("model_id") or p.name)
                    self.dim = int(meta.get("dim") or 512)
                    self.pooling = str(meta.get("pooling") or "cls")
                    self.query_prefix = str(
                        meta.get("query_prefix", DEFAULT_QUERY_PREFIX)
                    )
                else:
                    self.model_id = p.name
                    self.dim = 512

                tok = Tokenizer.from_file(str(p / "tokenizer.json"))
                tok.enable_truncation(max_length=self.max_length)
                tok.enable_padding(pad_id=0, pad_token="[PAD]")

                opts = ort.SessionOptions()
                opts.graph_optimization_level = (
                    ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                )
                opts.intra_op_num_threads = max(1, min(4, os.cpu_count() or 1))
                sess = ort.InferenceSession(
                    str(p / "model.onnx"),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
                self._tokenizer = tok
                self._session = sess
                self._input_names = {i.name for i in sess.get_inputs()}
                self.model_dir = p
                self._available = True
                return True
            except Exception as exc:
                self._error = f"load_failed:{type(exc).__name__}"
                return False

    @property
    def available(self) -> bool:
        return self._ensure_loaded()

    @property
    def status(self) -> dict:
        ok = self._ensure_loaded()
        return {
            "available": ok,
            "mode": "local_onnx" if ok else "lexical_fallback",
            "model_id": self.model_id if ok else None,
            "dim": self.dim if ok else 0,
            "model_dir": str(self.model_dir) if self.model_dir else None,
            "error": "" if ok else self._error,
        }

    def embed(
        self, texts: Iterable[str], *, is_query: bool = False, batch_size: int = 32
    ) -> np.ndarray:
        """Return (N, dim) L2-normalized float32 embeddings."""
        if not self._ensure_loaded():
            raise RuntimeError(f"Local embedding unavailable: {self._error}")
        raw = [str(t or "").strip() for t in texts]
        if not raw:
            return np.zeros((0, self.dim), dtype=np.float32)
        if is_query and self.query_prefix:
            proc = [self.query_prefix + t for t in raw]
        else:
            proc = [t if t else " " for t in raw]

        chunks: List[np.ndarray] = []
        bs = max(1, int(batch_size))
        for i in range(0, len(proc), bs):
            batch = proc[i : i + bs]
            encs = self._tokenizer.encode_batch(batch)
            ids = np.array([e.ids for e in encs], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
            feeds = {}
            if "input_ids" in self._input_names:
                feeds["input_ids"] = ids
            if "attention_mask" in self._input_names:
                feeds["attention_mask"] = mask
            if "token_type_ids" in self._input_names:
                feeds["token_type_ids"] = np.array(
                    [e.type_ids for e in encs], dtype=np.int64
                )
            outs = self._session.run(None, feeds)
            arr = np.asarray(outs[0], dtype=np.float32)
            if arr.ndim == 3:
                if self.pooling == "mean":
                    m = mask[:, :, None].astype(np.float32)
                    pooled = (arr * m).sum(axis=1) / np.maximum(m.sum(axis=1), 1e-6)
                else:
                    pooled = arr[:, 0, :]
            else:
                pooled = arr
            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            normed = pooled / np.maximum(norms, 1e-12)
            chunks.append(normed.astype(np.float32, copy=False))
        mat = np.vstack(chunks)
        if self.dim <= 0:
            self.dim = int(mat.shape[1])
        return mat

    def encode_blob(self, vec: np.ndarray) -> bytes:
        return np.asarray(vec, dtype=np.float32).tobytes()

    @staticmethod
    def decode_blob(blob: bytes, dim: int) -> np.ndarray:
        arr = np.frombuffer(blob, dtype=np.float32)
        if dim and arr.size != dim:
            raise ValueError(f"Vector dim mismatch: got {arr.size}, expected {dim}")
        return arr


_DEFAULT_LOCK = threading.Lock()
_DEFAULT_EMBEDDER: Optional[LocalOnnxEmbedder] = None


def get_default_embedder() -> LocalOnnxEmbedder:
    global _DEFAULT_EMBEDDER
    if _DEFAULT_EMBEDDER is None:
        with _DEFAULT_LOCK:
            if _DEFAULT_EMBEDDER is None:
                _DEFAULT_EMBEDDER = LocalOnnxEmbedder()
    return _DEFAULT_EMBEDDER
