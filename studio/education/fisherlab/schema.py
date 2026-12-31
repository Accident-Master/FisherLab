"""Additive idempotent SQLite schema migrations for FisherLab V3 (preserves all legacy tables)."""

from __future__ import annotations

import sqlite3
from pathlib import Path


FL_SCHEMA_VERSION = 3

FL_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS person_static(experiment_id TEXT,person_id TEXT,record TEXT NOT NULL,PRIMARY KEY(experiment_id,person_id));

CREATE TABLE IF NOT EXISTS fl_attempts(
 experiment_id TEXT,task_id TEXT,attempt INTEGER,event TEXT,at REAL,meta TEXT,
 PRIMARY KEY(experiment_id,task_id,attempt,event));
CREATE TRIGGER IF NOT EXISTS receipts_keep BEFORE DELETE ON fl_attempts BEGIN SELECT RAISE(ABORT,'immutable receipt'); END;
CREATE TRIGGER IF NOT EXISTS receipts_static BEFORE UPDATE ON fl_attempts BEGIN SELECT RAISE(ABORT,'immutable receipt'); END;
CREATE TABLE IF NOT EXISTS fl_inputs(experiment_id TEXT,task_id TEXT,body TEXT,
 PRIMARY KEY(experiment_id,task_id));


CREATE TABLE IF NOT EXISTS fl_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fl_worlds (
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    parent_branch_id TEXT,
    fork_round INTEGER,
    world_id TEXT NOT NULL,
    owner_token_hash TEXT NOT NULL,
    title TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    head_round INTEGER NOT NULL DEFAULT 0,
    max_rounds INTEGER NOT NULL,
    seed INTEGER NOT NULL,
    population_hash TEXT NOT NULL,
    graph_hash TEXT NOT NULL,
    engine_build_id TEXT NOT NULL,
    locked_config_json TEXT NOT NULL,
    formal_manifest_json TEXT,
    last_digest TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (experiment_id, branch_id)
);

CREATE TABLE IF NOT EXISTS fl_profiles (
    experiment_id TEXT NOT NULL,
    person_id TEXT NOT NULL,
    community_id TEXT NOT NULL,
    alias TEXT NOT NULL,
    profile_json TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    PRIMARY KEY (experiment_id, person_id)
);

CREATE TABLE IF NOT EXISTS fl_ties (
    experiment_id TEXT NOT NULL,
    network_json TEXT NOT NULL,
    PRIMARY KEY (experiment_id)
);

CREATE TABLE IF NOT EXISTS fl_checkpoints (
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    round INTEGER NOT NULL,
    frame_gz BLOB NOT NULL,
    digest TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (experiment_id, branch_id, round)
);

CREATE TABLE IF NOT EXISTS fl_round_deltas (
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    round INTEGER NOT NULL,
    base_digest TEXT NOT NULL,
    next_digest TEXT NOT NULL,
    delta_gz BLOB NOT NULL,
    metrics_json TEXT NOT NULL,
    task_usage_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (experiment_id, branch_id, round)
);

CREATE TABLE IF NOT EXISTS fl_events (
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    round INTEGER NOT NULL,
    source_id TEXT NOT NULL,
    source_label TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    target_id TEXT,
    PRIMARY KEY (experiment_id, branch_id, event_id)
);
CREATE INDEX IF NOT EXISTS idx_fl_events_br_r ON fl_events (experiment_id, branch_id, round);

CREATE TABLE IF NOT EXISTS fl_receipts (
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    receipt_id TEXT NOT NULL,
    round INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_label TEXT NOT NULL,
    recipient_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    upstream_receipt_id TEXT,
    UNIQUE (experiment_id, branch_id, round, event_id, recipient_id, channel),
    PRIMARY KEY (experiment_id, branch_id, receipt_id)
);
CREATE INDEX IF NOT EXISTS idx_fl_receipts_person ON fl_receipts (experiment_id, branch_id, recipient_id, round);
CREATE INDEX IF NOT EXISTS idx_fl_receipts_round ON fl_receipts (experiment_id, branch_id, round);

CREATE TABLE IF NOT EXISTS fl_choices (
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    round INTEGER NOT NULL,
    person_id TEXT NOT NULL,
    decision_kind TEXT NOT NULL,
    decision_id TEXT NOT NULL,
    source TEXT NOT NULL,
    comm TEXT NOT NULL,
    service_action TEXT NOT NULL,
    choice_json TEXT NOT NULL,
    PRIMARY KEY (experiment_id, branch_id, round, person_id, decision_kind)
);
CREATE INDEX IF NOT EXISTS idx_fl_choices_person ON fl_choices (experiment_id, branch_id, person_id, round);

CREATE TABLE IF NOT EXISTS fl_memory_notes (
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    person_id TEXT NOT NULL,
    cutoff_round INTEGER NOT NULL,
    summary_text TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (experiment_id, branch_id, person_id, cutoff_round)
);

CREATE TABLE IF NOT EXISTS fl_interview_threads (
    thread_id TEXT PRIMARY KEY,
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    person_id TEXT NOT NULL,
    cutoff_round INTEGER NOT NULL,
    snapshot_digest TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (experiment_id, branch_id, person_id, snapshot_digest)
);

CREATE TABLE IF NOT EXISTS fl_interview_turns (
    thread_id TEXT NOT NULL,
    turn_no INTEGER NOT NULL,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    source TEXT NOT NULL,
    uncertainty TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL,
    facts_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (thread_id, turn_no)
);

CREATE TABLE IF NOT EXISTS fl_surveys (
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    survey_id TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    round INTEGER NOT NULL,
    snapshot_digest TEXT NOT NULL,
    design_json TEXT NOT NULL,
    questionnaire_json TEXT NOT NULL,
    manifest_json TEXT,
    estimate_json TEXT,
    prediction_json TEXT,
    revealed INTEGER NOT NULL DEFAULT 0,
    reveal_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (experiment_id, branch_id, survey_id)
);

CREATE TABLE IF NOT EXISTS fl_survey_invites (
    survey_id TEXT NOT NULL,
    person_id TEXT NOT NULL,
    seq_no INTEGER NOT NULL,
    status TEXT NOT NULL,
    inclusion_prob REAL,
    source TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (survey_id, person_id)
);
CREATE INDEX IF NOT EXISTS idx_fl_invites_disp ON fl_survey_invites (survey_id, status);

CREATE TABLE IF NOT EXISTS fl_survey_answers (
    survey_id TEXT NOT NULL,
    person_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    value_json TEXT,
    missing_reason TEXT,
    skip_reason TEXT,
    evidence_ids_json TEXT NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (survey_id, person_id, item_id)
);

CREATE TABLE IF NOT EXISTS fl_plans (
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    round INTEGER NOT NULL,
    plan_id TEXT NOT NULL,
    plan_digest TEXT NOT NULL,
    status TEXT NOT NULL,
    plan_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (experiment_id, branch_id, round)
);

CREATE TABLE IF NOT EXISTS fl_proofs (
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    round INTEGER NOT NULL,
    plan_digest TEXT NOT NULL,
    stage TEXT NOT NULL,
    verified INTEGER NOT NULL,
    manifest_hash TEXT,
    output_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (experiment_id, branch_id, round, stage)
);

CREATE TABLE IF NOT EXISTS fl_job_usage(
    experiment_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    cache_hit_tokens INTEGER,
    tariff TEXT,
    PRIMARY KEY(experiment_id,task_id)
);
CREATE TABLE IF NOT EXISTS fl_task_times(experiment_id TEXT, task_id TEXT, latency_ms INTEGER, PRIMARY KEY(experiment_id, task_id));
CREATE TABLE IF NOT EXISTS fl_jobs (
    experiment_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    round INTEGER NOT NULL,
    task_kind TEXT NOT NULL,
    person_id TEXT,
    input_digest TEXT NOT NULL,
    status TEXT NOT NULL,
    origin TEXT NOT NULL,
    model TEXT,
    actual_model TEXT,
    reason_code TEXT,
    detail_zh TEXT,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    reserved_micro_cny INTEGER NOT NULL DEFAULT 0,
    actual_micro_cny INTEGER NOT NULL DEFAULT 0,
    usage_estimated INTEGER NOT NULL DEFAULT 0,
    result_json TEXT,
    lease_owner TEXT,
    lease_until TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (experiment_id, task_id)
);
CREATE TRIGGER IF NOT EXISTS fl_ledger_commit AFTER UPDATE OF status ON fl_jobs
 WHEN NEW.status='APPLIED' AND OLD.status='VALIDATED'
 BEGIN
 INSERT OR IGNORE INTO fl_attempts SELECT NEW.experiment_id,NEW.task_id,max(attempt),'commit',strftime('%s','now'),
 json_object('round',NEW.round,'branch',NEW.branch_id,'slot',NEW.task_id)
 FROM fl_attempts WHERE experiment_id=NEW.experiment_id AND task_id=NEW.task_id HAVING count(*)>0;
 END;
CREATE INDEX IF NOT EXISTS idx_fl_jobs_status ON fl_jobs (experiment_id, status);

CREATE TABLE IF NOT EXISTS fl_provider_log(
    experiment_id TEXT,task_id TEXT,vendor TEXT,host TEXT,pricing TEXT,run_mode TEXT,
    PRIMARY KEY(experiment_id,task_id));
CREATE TABLE IF NOT EXISTS fl_cash_versions(
    version INTEGER PRIMARY KEY AUTOINCREMENT, experiment_id TEXT, micro INTEGER, used INTEGER,
    held INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS fl_budget_entries (
    experiment_id TEXT PRIMARY KEY,
    max_requests INTEGER NOT NULL DEFAULT 30,
    max_input_tokens INTEGER NOT NULL DEFAULT 120000,
    max_output_tokens INTEGER NOT NULL DEFAULT 24000,
    max_cost_micro_cny INTEGER NOT NULL DEFAULT 0,
    reserved_requests INTEGER NOT NULL DEFAULT 0,
    reserved_input_tokens INTEGER NOT NULL DEFAULT 0,
    reserved_output_tokens INTEGER NOT NULL DEFAULT 0,
    reserved_micro_cny INTEGER NOT NULL DEFAULT 0,
    used_requests INTEGER NOT NULL DEFAULT 0,
    used_input_tokens INTEGER NOT NULL DEFAULT 0,
    used_output_tokens INTEGER NOT NULL DEFAULT 0,
    used_micro_cny INTEGER NOT NULL DEFAULT 0,
    frozen_unknown_requests INTEGER NOT NULL DEFAULT 0,
    frozen_unknown_micro_cny INTEGER NOT NULL DEFAULT 0,
    emergency_stop INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fl_commands (
    owner_scope TEXT NOT NULL,
    command_id TEXT NOT NULL,
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    expected_revision INTEGER NOT NULL,
    kind TEXT NOT NULL,
    payload_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (owner_scope, command_id)
);

CREATE TABLE IF NOT EXISTS fl_rag_sources (
    experiment_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    title TEXT NOT NULL,
    as_of TEXT NOT NULL,
    digest TEXT NOT NULL,
    version TEXT NOT NULL,
    text TEXT NOT NULL,
    delivered_to_json TEXT NOT NULL,
    PRIMARY KEY (experiment_id, doc_id)
);

CREATE TABLE IF NOT EXISTS fl_memory_docs (
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    person_id TEXT NOT NULL,
    round INTEGER NOT NULL,
    doc_id TEXT NOT NULL,
    layer TEXT NOT NULL,
    kind TEXT NOT NULL,
    source_id TEXT NOT NULL DEFAULT '',
    source_label TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
    importance REAL NOT NULL DEFAULT 0.5,
    created_at TEXT NOT NULL,
    PRIMARY KEY (experiment_id, branch_id, person_id, doc_id)
);
CREATE INDEX IF NOT EXISTS idx_fl_mem_docs_scope
    ON fl_memory_docs (experiment_id, branch_id, person_id, round);

CREATE TABLE IF NOT EXISTS fl_memory_vectors (
    experiment_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    person_id TEXT NOT NULL,
    round INTEGER NOT NULL,
    doc_id TEXT NOT NULL,
    embed_model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vec_blob BLOB NOT NULL,
    PRIMARY KEY (experiment_id, branch_id, person_id, doc_id, embed_model)
);
CREATE INDEX IF NOT EXISTS idx_fl_mem_vecs_scope
    ON fl_memory_vectors (experiment_id, branch_id, person_id, embed_model, round);

CREATE TABLE IF NOT EXISTS fl_compare_runs (
    compare_id TEXT PRIMARY KEY,
    owner_token_hash TEXT NOT NULL,
    base_experiment_id TEXT NOT NULL,
    title TEXT NOT NULL,
    factor_a_json TEXT NOT NULL,
    factor_b_json TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fl_drafts (
    draft_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def connect_fl(db_path: str | Path) -> sqlite3.Connection:
    from .commands import assert_qa_db_isolated

    assert_qa_db_isolated(db_path)
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=20.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=15000;")
    return conn


def ensure_fl_schema(db_path: str | Path) -> None:
    """Idempotently create FisherLab V3 tables without altering legacy tables."""
    conn = connect_fl(db_path)
    try:
        conn.executescript(FL_SCHEMA_SQL)
        conn.execute(
            "INSERT INTO fl_meta (key, value) VALUES ('schema_version', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE fl_meta.value IS NOT excluded.value",
            (str(FL_SCHEMA_VERSION),),
        )
    finally:
        conn.close()
