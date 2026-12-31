"""Deterministic, addressable pseudo-randomness.

The whole engine is stateless: every random draw is a pure function of an
explicit address (seed, round, actor, decision type, ...).  We therefore never
carry a mutable PRNG across calls, which is what makes A/B counterfactual
branches share exogenous draws for free, and what makes replay exact.

Rules enforced here (see docs/MODEL.md):

* no ``random`` module state, no ``hash()`` (PYTHONHASHSEED varies per process);
* no ``branch_id``, request ordering, or log length may enter an address;
* addresses are joined with a separator so ``("ab", "c")`` and ``("a", "bc")``
  are distinct.
"""

from __future__ import annotations

import hashlib
from typing import Any, Iterable, List, Sequence

_SEP = b"\x1f"
_U64 = float(1 << 64)


def _feed(hasher: Any, parts: Iterable[Any]) -> None:
    for part in parts:
        hasher.update(str(part).encode("utf-8"))
        hasher.update(_SEP)


def address(*parts: Any) -> str:
    """A human-readable canonical address, for audit records only."""
    return "|".join(str(p) for p in parts)


def uniform01(*parts: Any) -> float:
    """A deterministic float in ``[0, 1)`` addressed by ``parts``."""
    h = hashlib.blake2b(digest_size=8)
    _feed(h, parts)
    return int.from_bytes(h.digest(), "big") / _U64


def randint_below(limit: int, *parts: Any) -> int:
    """A deterministic integer in ``[0, limit)``."""
    if limit <= 0:
        raise ValueError("limit must be positive")
    if limit == 1:
        return 0
    # Rejection-free enough at these scales: 64-bit uniform, modulo bias is
    # bounded by limit / 2**64 and is irrelevant for simulation use.
    h = hashlib.blake2b(digest_size=8)
    _feed(h, parts)
    return int.from_bytes(h.digest(), "big") % limit


def bernoulli(p: float, *parts: Any) -> bool:
    """True with probability ``p``; ``p <= 0`` is always False."""
    if p <= 0.0:
        return False
    if p >= 1.0:
        return True
    return uniform01(*parts) < p


def permutation(items: Sequence[Any], *parts: Any) -> List[Any]:
    """Deterministic Fisher-Yates permutation of ``items``."""
    out = list(items)
    n = len(out)
    for i in range(n - 1, 0, -1):
        j = randint_below(i + 1, *parts, "perm", i)
        out[i], out[j] = out[j], out[i]
    return out


def sample_without_replacement(pop: Sequence[Any], k: int, *parts: Any) -> List[Any]:
    """Deterministic simple random sample of size ``k`` **without** replacement.

    Preserves population order in the returned list so that downstream
    bookkeeping is independent of the sampling order.
    """
    if k < 0:
        raise ValueError("k must be non-negative")
    if k == 0:
        return []
    if k >= len(pop):
        return list(pop)
    order = permutation(list(range(len(pop))), *parts)
    chosen = set(order[:k])
    return [pop[i] for i in range(len(pop)) if i in chosen]


def choose(items: Sequence[Any], *parts: Any) -> Any:
    """Pick one element deterministically."""
    if not items:
        raise ValueError("cannot choose from an empty sequence")
    return items[randint_below(len(items), *parts)]
