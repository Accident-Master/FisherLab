"""Strict local Lean 4 formal bridge (`fisherlab_eval`).

Security & Honesty Guarantees (V3 §7.2):
- NEVER fakes verification in Python. If Lean 4 binary or verified manifest is absent,
  `probe_formal_status()` returns `available=False` with honest BLOCKED explanation.
- Runs pre-built, SHA-256-verified executable strictly via `subprocess.run(..., shell=False)`
  with scrubbed environment (ZERO API keys!), fixed cwd, input size cap, and timeout.
- Verifies manifest build exit code, forbidden tactics check (`sorry`/`admit`/`native_decide`),
  allowed axioms whitelist, source hashes, and executable SHA-256 before every formal call.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

STUDIO_ROOT = Path(__file__).resolve().parents[2]
LAB_ROOT = STUDIO_ROOT.parent
DEFAULT_FORMAL_DIR = LAB_ROOT / "formal"

ALLOWED_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})
MAX_FORMAL_STDIN_BYTES = 16 * 1024 * 1024
FORMAL_TIMEOUT_S = 30.0


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def find_lean_tools(formal_dir: Path | None = None) -> dict[str, str | None]:
    fdir = (formal_dir or DEFAULT_FORMAL_DIR).resolve()
    local_bin = LAB_ROOT / "formal" / ".toolchain" / "bin"

    def _find(name: str) -> str | None:
        for cand in (local_bin / f"{name}.exe", local_bin / name):
            if cand.is_file():
                return str(cand)
        return shutil.which(name)

    return {
        "lean": _find("lean"),
        "lake": _find("lake"),
        "elan": _find("elan"),
    }


def probe_formal_status(formal_dir: Path | None = None) -> dict[str, Any]:
    """Inspect Lean 4 toolchain, manifest, proof axioms, and `fisherlab_eval` binary integrity."""
    fdir = (formal_dir or DEFAULT_FORMAL_DIR).resolve()
    tools = find_lean_tools(fdir)
    manifest_path = fdir / "manifest.json"
    eval_exe = None
    for cand in (
        fdir / ".lake" / "build" / "bin" / "fisherlab_eval.exe",
        fdir / ".lake" / "build" / "bin" / "fisherlab_eval",
    ):
        if cand.is_file():
            eval_exe = cand
            break

    status: dict[str, Any] = {
        "available": False,
        "status_code": "FORMAL_UNAVAILABLE",
        "formal_dir": str(fdir),
        "tools": tools,
        "manifest_found": manifest_path.is_file(),
        "executable": str(eval_exe) if eval_exe else None,
        "reason_zh": "",
        "manifest": None,
        "theorems": [],
    }

    if not manifest_path.is_file():
        if not tools["lean"] or not tools["lake"]:
            status["reason_zh"] = (
                "未检测到可用 Lean 4 / Lake 工具链且缺少已构建 manifest.json。"
                "自然基线可按未形式核验规则运行，但禁止标绿或进入正式证明组。"
            )
        else:
            status["reason_zh"] = (
                "检测到 Lean 工具链，但尚未运行构建生成 manifest.json 与 fisherlab_eval。"
            )
        return status

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        status["status_code"] = "INVALID_PROOF"
        status["reason_zh"] = "formal/manifest.json 解析失败。"
        return status

    if not isinstance(manifest, dict):
        status["status_code"] = "INVALID_PROOF"
        status["reason_zh"] = "formal/manifest.json 必须是 JSON 对象。"
        return status

    if manifest.get("build_exit_code") != 0 or manifest.get("axioms_ok") is not True:
        status["status_code"] = "INVALID_PROOF"
        status["reason_zh"] = "形式化构建或公理检查未通过。"
        return status

    evidence = fdir / "audit"
    try:
        assert_ok = (
            manifest.get("version") == "3.3.2"
            and manifest["private_diff"]["rows"] >= 5000
            and manifest["private_diff"]["mismatches"] == 0
            and "4.37.1" in manifest["compiler"]
            and _sha256_file(manifest_path)
            == (evidence / "formal.lock").read_text().strip()
            and manifest["proof_sha256"] == _sha256_file(evidence / "axioms.log")
            and len(manifest["theorems"]) >= 35
            and manifest["source_hashes"]
            and manifest["differential"]["rows"] >= 10000
            and manifest["differential"]["mismatches"] == 0
        )
    except (OSError, KeyError, TypeError, ValueError):
        assert_ok = False
    if not assert_ok:
        status.update(
            status_code="INVALID_PROOF",
            reason_zh="构建锁、差分或公理证据缺失或不一致。",
        )
        return status
    # Check allowed axioms strictly
    for thm in manifest.get("theorems") or []:
        axs = set(thm.get("axioms") or [])
        illegal = axs - ALLOWED_AXIOMS
        if illegal:
            status["status_code"] = "INVALID_PROOF"
            status["reason_zh"] = (
                f"定理 {thm.get('name')} 含未批准公理：{sorted(illegal)}。"
            )
            return status

    # Verify source hashes
    for rel, expected_hash in (manifest.get("source_hashes") or {}).items():
        src_file = fdir / rel
        if not src_file.is_file() or _sha256_file(src_file) != expected_hash:
            status["status_code"] = "INVALID_PROOF"
            status["reason_zh"] = (
                f"源码 {rel} 摘要与已构建 manifest 不一致，需重新构建验证。"
            )
            return status

    if eval_exe is None:
        status["reason_zh"] = "缺少已编译的 fisherlab_eval 可执行程序。"
        return status

    expected_exe_hash = manifest.get("executable_sha256")
    if not expected_exe_hash or _sha256_file(eval_exe) != expected_exe_hash:
        status["status_code"] = "INVALID_PROOF"
        status["reason_zh"] = "fisherlab_eval 可执行文件摘要校验失败，拒绝执行。"
        return status

    status.update(
        {
            "available": True,
            "manifest_hash": _sha256_file(manifest_path),
            "status_code": "OK",
            "reason_zh": "Lean 4 构建与公理清单校验通过（仅证明模型规则局部性质，不证明现实理论为真）。",
            "manifest": manifest,
            "theorems": list(manifest.get("theorems") or []),
        }
    )
    return status


def run_formal_batch(
    batch_input: dict[str, Any],
    *,
    formal_dir: Path | None = None,
    timeout_s: float = FORMAL_TIMEOUT_S,
    engine_events=None,
) -> tuple[bool, dict[str, Any]]:
    """Run compiled `fisherlab_eval` over one round batch (JSONL, shell=False, zero API keys)."""
    fdir = (formal_dir or DEFAULT_FORMAL_DIR).resolve()
    probe = probe_formal_status(fdir)
    if not probe["available"]:
        return False, {"code": probe["status_code"], "message_zh": probe["reason_zh"]}

    exe = Path(probe["executable"])
    raw_in = json.dumps(batch_input, ensure_ascii=False, allow_nan=False).encode(
        "utf-8"
    )
    if len(raw_in) > MAX_FORMAL_STDIN_BYTES:
        return False, {
            "code": "INVALID_INPUT",
            "message_zh": "形式化批处理输入超出 16 MiB 上限。",
        }

    # Scrubbed minimal environment: NEVER pass API keys or proxy secrets to external binary
    safe_env = {
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "WINDIR": os.environ.get("WINDIR", ""),
        "PYTHONUTF8": "1",
    }
    try:
        proc = subprocess.run(
            [str(exe), "--batch-json"],
            input=raw_in,
            capture_output=True,
            timeout=timeout_s,
            cwd=str(fdir),
            env=safe_env,
            shell=False,
        )
    except subprocess.TimeoutExpired:
        return False, {
            "code": "FORMAL_UNAVAILABLE",
            "message_zh": f"Lean 计算器执行超时（>{timeout_s}s）。",
        }
    except Exception as exc:
        return False, {
            "code": "FORMAL_UNAVAILABLE",
            "message_zh": f"Lean 计算器启动失败：{type(exc).__name__}",
        }

    if proc.returncode != 0:
        return False, {
            "code": "INVALID_PROOF",
            "message_zh": f"Lean 计算器返回非零退出码 {proc.returncode}。",
        }

    try:
        out = json.loads(proc.stdout.decode("utf-8", errors="strict"))
    except Exception:
        return False, {
            "code": "INVALID_PROOF",
            "message_zh": "Lean 计算器输出非合法 UTF-8 JSON。",
        }

    if not isinstance(out, dict):
        return False, {
            "code": "INVALID_PROOF",
            "message_zh": "Lean 计算器输出顶层必须是对象。",
        }

    # Validate envelope identity & row ID set
    if out.get("schema") != batch_input.get("schema") or out.get(
        "plan_hash"
    ) != batch_input.get("plan_hash"):
        return False, {
            "code": "PLAN_MISMATCH",
            "message_zh": "Lean 输出 schema 或 plan_hash 与请求不一致。",
        }
    if int(out.get("round", -1)) != int(batch_input.get("round", -2)):
        return False, {"code": "INVALID_PROOF", "message_zh": "Lean 输出轮次不匹配。"}

    if batch_input.get("stage") == "private":
        from wfl_engine.fisherlab.dynamics import evolve

        expected = [evolve(**r) for r in batch_input["rows"]]
        if out.get("stage") != "private" or out.get("rows") != expected:
            return False, dict(
                code="INVALID_PROOF", message_zh="私态更新与 Lean 不一致"
            )
        out.update(
            manifest_hash=_sha256_file(fdir / "manifest.json"),
            input_hash=hashlib.sha256(raw_in).hexdigest(),
            output_hash=hashlib.sha256(proc.stdout).hexdigest(),
        )
        return True, out
    expected_ids = {str(r["row_id"]) for r in batch_input.get("rows") or []}
    rows_out = out.get("rows")
    if not isinstance(rows_out, list):
        return False, {
            "code": "INVALID_PROOF",
            "message_zh": "Lean 输出缺少 rows 数组。",
        }
    actual_ids = {str(r.get("row_id", "")) for r in rows_out if isinstance(r, dict)}
    if actual_ids != expected_ids or len(rows_out) != len(expected_ids):
        return False, {
            "code": "INVALID_PROOF",
            "message_zh": "Lean 输出 row_id 集合或数量与输入不一致。",
        }

    for r in rows_out:
        fbp = r.get("final_bp")
        if not isinstance(fbp, dict):
            return False, {
                "code": "INVALID_PROOF",
                "message_zh": f"Lean 行 {r.get('row_id')} 缺少 final_bp。",
            }
        for ch, val in fbp.items():
            if (
                isinstance(val, bool)
                or not isinstance(val, int)
                or val < 0
                or val > 10000
            ):
                return False, {
                    "code": "INVALID_PROOF",
                    "message_zh": f"Lean 输出越界 {ch}={val!r}。",
                }

    if engine_events is None:
        from wfl_engine.fisherlab import events as engine_events
    _aggregate_mechanisms = engine_events._aggregate_mechanisms
    base_channel_probs = engine_events.base_channel_probs

    stage = batch_input["stage"]
    if (
        stage not in ("deliver", "decide")
        or stage != out.get("stage")
        or len(expected_ids) != len(batch_input["rows"])
    ):
        return False, dict(code="INVALID_PROOF", message_zh="阶段或行标识不匹配。")
    for before, after in zip(batch_input["rows"], rows_out):
        obs = before["obs"]
        final, con, _ = _aggregate_mechanisms(
            batch_input["locked_plan"], obs, stage=stage
        )
        allowed = {
            k: before["draws"].get(k, 0) < v
            and (
                k == "reach"
                or obs["has_upstream_receipt"]
                and (
                    k != "apply" or before.get("service", "none") in ("none", "blocked")
                )
            )
            for k, v in final.items()
        }
        expected = dict(
            row_id=before["row_id"],
            checked=True,
            final_bp=final,
            base_bp=base_channel_probs(obs),
            contributions=con,
            allowed=allowed,
        )
        if json.dumps(expected, sort_keys=True) != json.dumps(after, sort_keys=True):
            return False, dict(
                code="INVALID_PROOF", message_zh="Lean 逐行复算不一致，拒绝提交。"
            )
    out.update(
        manifest_hash=_sha256_file(fdir / "manifest.json"),
        input_hash=hashlib.sha256(raw_in).hexdigest(),
        output_hash=hashlib.sha256(proc.stdout).hexdigest(),
    )
    return True, out


def verified_dispatch(dispatch, request, formal_dir=None):
    # Legacy compatibility loaders can replace sys.modules. Use the same
    # module objects as this dispatch function, including its ContextVar.
    engine_events = getattr(dispatch, "__globals__", {}).get("fl_events")
    if engine_events is None:
        from wfl_engine.fisherlab import events as engine_events
    formal_runner = engine_events.formal_runner
    WflError = engine_events.WflError

    def evaluate(data):
        ok, out = run_formal_batch(
            data, formal_dir=formal_dir, engine_events=engine_events
        )
        if not ok:
            raise WflError(out["code"], out["message_zh"])
        return out

    token = formal_runner.set(evaluate)
    try:
        return dispatch(request)
    finally:
        formal_runner.reset(token)
