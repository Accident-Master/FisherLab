"""FisherLab V3.0 policy diffusion and virtual social survey engine (`fisherlab.v1`).

All modules in this package are pure / explicit-state functions:
- Zero network calls, zero API keys, zero SQLite access, zero Streamlit imports.
- Exact integer basis-point arithmetic (`0..10000`) aligned with `formal/FisherLab/*.lean`.
"""

from . import events, experiments, measures, memory, network, policy, population, sampling
from .contracts import (
    BPS_MAX,
    CHANNELS,
    COMM_ACTIONS,
    DRAW_MAX,
    EXTENSION_DECLARATION,
    FISHERLAB_EXTENSION,
    FISHERLAB_OPS,
    FISHERLAB_SCHEMA_VERSION,
    MAX_AGENTS,
    MAX_COMM_INBOX,
    MAX_DEGREE,
    MAX_ROUNDS,
    NETWORK_KINDS,
    POLICY_STAGES,
    PROJECTION_VERSION,
    SERVICE_ACTIONS,
    SERVICE_STATES,
)

__all__ = [
    "events",
    "experiments",
    "measures",
    "memory",
    "network",
    "policy",
    "population",
    "sampling",
    "BPS_MAX",
    "CHANNELS",
    "COMM_ACTIONS",
    "DRAW_MAX",
    "EXTENSION_DECLARATION",
    "FISHERLAB_EXTENSION",
    "FISHERLAB_OPS",
    "FISHERLAB_SCHEMA_VERSION",
    "MAX_AGENTS",
    "MAX_COMM_INBOX",
    "MAX_DEGREE",
    "MAX_ROUNDS",
    "NETWORK_KINDS",
    "POLICY_STAGES",
    "PROJECTION_VERSION",
    "SERVICE_ACTIONS",
    "SERVICE_STATES",
]
