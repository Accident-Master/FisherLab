"""WFL engine: deterministic offline agent-based social simulation.

Public surface is a single function::

    from wfl_engine.api import dispatch
    reply = dispatch(request)

Everything else in this package is internal.  See docs/HANDOFF.md.
"""

from .domain import (
    PROTOCOL,
    ENGINE_VERSION,
    MODEL_VERSION,
    SNAPSHOT_SCHEMA,
    WflError,
)

__all__ = [
    "PROTOCOL",
    "ENGINE_VERSION",
    "MODEL_VERSION",
    "SNAPSHOT_SCHEMA",
    "WflError",
]
