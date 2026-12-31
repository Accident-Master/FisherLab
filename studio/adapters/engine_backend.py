"""Safe EngineBackend consuming verified DeepSeek engine releases via WFL/1.0.

Rules enforced per spec §05:
- Never hot-load directly from mutable `engine/wfl_engine` source directories.
- Read `engine/releases/READY.json`, strictly verify `protocol == "WFL/1.0"`,
  `tests_passed is True`, safe `build_id`, and `relative_dir == build_id` without
  following symlinks/reparse points outside `releases/`.
- Copy the verified release into `studio/runtime/integration/<build_id>/`.
- Run contract smoke checks in a clean subprocess with `PYTHONDONTWRITEBYTECODE=1`.
- Never silently fall back to FixtureBackend when the real engine fails.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .protocol import (
    PROTOCOL_VERSION,
    assert_json_roundtrip,
    make_error,
    validate_reply,
)

BUILD_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
STUDIO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENGINE_DIR = STUDIO_ROOT.parent / "engine"
INTEGRATION_ROOT = STUDIO_ROOT / "runtime" / "integration"
ACTIVE_MANIFEST_PATH = INTEGRATION_ROOT / "active_build.json"


def get_engine_dir() -> Path:
    env_override = os.environ.get("WFL_ENGINE_DIR")
    return Path(env_override).resolve() if env_override else DEFAULT_ENGINE_DIR.resolve()


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _has_symlink_component(path: Path, stop_at: Path) -> bool:
    """Reject symlinks and Windows NTFS reparse points / directory junctions."""
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    current = path
    while True:
        try:
            if current.is_symlink():
                return True
            if reparse_flag:
                attrs = getattr(os.lstat(current), "st_file_attributes", 0)
                if attrs & reparse_flag:
                    return True
        except OSError:
            return True
        if current == stop_at or current.parent == current:
            break
        current = current.parent
    return False


def find_forbidden_keys_in_obj(obj: Any, forbidden: frozenset[str] | set[str]) -> set[str]:
    """Recursively inspect JSON dict keys only (never falsely flag comment string values)."""
    found: set[str] = set()
    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k in forbidden:
                    found.add(str(k))
                _walk(v)
        elif isinstance(node, list):
            for item in node:
                _walk(item)
    _walk(obj)
    return found


def inspect_ready_manifest(engine_dir: Path | None = None) -> dict[str, Any]:
    """Validate `engine/releases/READY.json` without executing any engine code."""
    eng_dir = (engine_dir or get_engine_dir()).resolve()
    releases_dir = eng_dir / "releases"
    ready_path = releases_dir / "READY.json"
    result: dict[str, Any] = {
        "engine_dir": str(eng_dir),
        "ready_path": str(ready_path),
        "ready": False,
        "reason": "",
        "manifest": None,
        "release_dir": None,
    }
    if not ready_path.exists():
        result["reason"] = "尚未检测到 engine/releases/READY.json。"
        return result
    if ready_path.is_symlink():
        result["reason"] = "拒绝读取符号链接形式的 READY.json。"
        return result
    try:
        manifest = json.loads(ready_path.read_text(encoding="utf-8"))
    except Exception as exc:
        result["reason"] = f"READY.json 解析失败：{exc}"
        return result
    if not isinstance(manifest, dict):
        result["reason"] = "READY.json 根节点必须是 JSON 对象。"
        return result
    if manifest.get("protocol") != PROTOCOL_VERSION:
        result["reason"] = f"协议不匹配：期望 {PROTOCOL_VERSION}，实际 {manifest.get('protocol')!r}。"
        return result
    if manifest.get("tests_passed") is not True:
        result["reason"] = "发布物 tests_passed 不为 true，拒绝接入。"
        return result
    build_id = str(manifest.get("build_id", ""))
    relative_dir = str(manifest.get("relative_dir", ""))
    if not BUILD_ID_RE.match(build_id):
        result["reason"] = f"非法 build_id：{build_id!r}。"
        return result
    if relative_dir != build_id or "/" in relative_dir or "\\" in relative_dir or relative_dir in (".", ".."):
        result["reason"] = f"relative_dir 必须是 build_id 的直接子目录名，实际：{relative_dir!r}。"
        return result
    release_dir = releases_dir / relative_dir
    if not release_dir.exists() or not release_dir.is_dir():
        result["reason"] = f"发布目录不存在：{release_dir}"
        return result
    if _has_symlink_component(release_dir, releases_dir) or not _is_within(release_dir, releases_dir):
        result["reason"] = "发布目录越界或包含外部符号链接，拒绝接入。"
        return result
    pkg_dir = release_dir / "wfl_engine"
    if not pkg_dir.is_dir() or not (pkg_dir / "api.py").is_file():
        result["reason"] = "发布目录缺少 wfl_engine/api.py。"
        return result
    result.update({
        "ready": True,
        "reason": "READY 校验通过。",
        "manifest": manifest,
        "release_dir": str(release_dir),
    })
    return result


def stage_release(release_dir: Path, build_id: str, integration_root: Path | None = None) -> Path:
    """Copy a verified release snapshot into studio/runtime/integration/<build_id>/."""
    root = (integration_root or INTEGRATION_ROOT).resolve()
    root.mkdir(parents=True, exist_ok=True)
    dest = root / build_id
    if dest.exists():
        # Reuse existing staged copy only if complete; avoid mutating in place
        if (dest / "wfl_engine" / "api.py").is_file():
            return dest
        shutil.rmtree(dest)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f"staging_{build_id}_", dir=str(root)))
    try:
        shutil.copytree(
            release_dir,
            tmp_dir / "payload",
            symlinks=False,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".pytest_cache"),
        )
        shutil.move(str(tmp_dir / "payload"), str(dest))
    finally:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
    return dest


def run_contract_smoke_subprocess(staged_dir: Path, python_exe: str | None = None) -> tuple[bool, dict[str, Any]]:
    """Run WFL/1.0 contract check against a staged release in an isolated subprocess."""
    exe = python_exe or sys.executable
    script = r"""
import json, sys
from pathlib import Path
staged = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(staged))
from wfl_engine.api import dispatch

report = {"checks": [], "ok": True, "engine_version": None, "capabilities": []}

def check(name, req):
    rep = dispatch(req)
    assert isinstance(rep, dict), f"{name}: reply not dict"
    json.dumps(rep, allow_nan=False)
    assert rep.get("protocol") == "WFL/1.0", f"{name}: bad protocol"
    assert rep.get("request_id") == req["request_id"], f"{name}: request_id mismatch"
    report["checks"].append({"name": name, "ok": bool(rep.get("ok")), "error": rep.get("error")})
    return rep

h = check("health", {"protocol": "WFL/1.0", "request_id": "smk-h", "op": "health", "payload": {}})
assert h.get("ok"), f"health failed: {h}"
report["engine_version"] = h["data"].get("engine_version")
report["capabilities"] = h["data"].get("capabilities", [])

# Reject fake fixture-1 snapshot
fk = check("reject_fixture", {
    "protocol": "WFL/1.0",
    "request_id": "smk-fk",
    "op": "survey",
    "payload": {
        "snapshot": {"schema_version": "fixture-1", "fixture": "survey60"},
        "design": {"method": "srs", "n": 20, "seed": 42, "response": "full", "wording": "neutral", "anonymous": True},
    },
})
if fk.get("ok"):
    report["ok"] = False
    report["checks"][-1]["note"] = "Real engine MUST reject fixture-1 snapshot."

cr = check("create", {"protocol": "WFL/1.0", "request_id": "smk-c", "op": "create", "payload": {"scenario": "campus_gate", "seed": 42, "n": 60, "rounds": 6, "params": {"pressure": 2.0, "feedback": True, "cooldown": 0}}})
assert cr.get("ok"), f"create failed: {cr}"
snap = cr["data"]["snapshot"]
view = cr["data"]["view"]
FORBIDDEN_KEYS = {"private_stance", "private_nodes", "private_support_n", "private_support_rate", "truth", "decisions", "snapshot", "audits"}
def _find_keys(obj, out):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in FORBIDDEN_KEYS:
                out.add(k)
            _find_keys(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _find_keys(item, out)
leaked = set()
_find_keys(view, leaked)
assert not leaked, f"forbidden key leak in view: {sorted(leaked)}"

st = check("step", {"protocol": "WFL/1.0", "request_id": "smk-s", "op": "step", "payload": {"snapshot": snap}})
assert st.get("ok"), f"step failed: {st}"
snap1 = st["data"]["snapshot"]

sv = check("survey_census", {"protocol": "WFL/1.0", "request_id": "smk-sv", "op": "survey", "payload": {"snapshot": snap1, "design": {"method": "census", "n": None, "seed": 42, "response": "full", "wording": "neutral", "anonymous": True}}})
assert sv.get("ok"), f"survey failed: {sv}"
assert sv["data"]["result"]["support_n"] == 36 and sv["data"]["result"]["valid_n"] == 60, f"unexpected census: {sv}"

rv = check("reveal", {"protocol": "WFL/1.0", "request_id": "smk-r", "op": "reveal", "payload": {"snapshot": snap1, "designs": [{"method": "census", "n": None, "seed": 42, "response": "full", "wording": "neutral", "anonymous": True}]}})
assert rv.get("ok"), f"reveal failed: {rv}"
assert rv["data"]["truth"]["n"] == 60, f"unexpected truth: {rv}"

iv = check("interview", {"protocol": "WFL/1.0", "request_id": "smk-i", "op": "interview", "payload": {"snapshot": snap1, "agent_id": view["nodes"][0]["id"], "question": "你看到了什么？", "history": []}})
assert iv.get("ok"), f"interview failed: {iv}"

fk_ok = check("fork_none", {"protocol": "WFL/1.0", "request_id": "smk-f", "op": "fork", "payload": {"snapshot": snap1, "intervention": {"kind": "none"}}})
assert fk_ok.get("ok"), f"fork failed: {fk_ok}"

sv0 = check("survey_zero_resp", {"protocol": "WFL/1.0", "request_id": "smk-sv0", "op": "survey", "payload": {"snapshot": snap1, "design": {"method": "srs", "n": 20, "seed": 42, "response": "none", "wording": "neutral", "anonymous": True}}})
assert sv0.get("ok") and sv0["data"]["result"]["support_rate"] is None, f"zero response must be None: {sv0}"

print(json.dumps(report, ensure_ascii=False))
"""
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run(
        [exe, "-B", "-c", script, str(staged_dir)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=str(STUDIO_ROOT),
    )
    if proc.returncode != 0:
        return False, {
            "returncode": proc.returncode,
            "stdout": proc.stdout[-2000:],
            "stderr": proc.stderr[-2000:],
        }
    try:
        parsed = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception as exc:
        return False, {"parse_error": str(exc), "stdout": proc.stdout[-2000:], "stderr": proc.stderr[-2000:]}
    return bool(parsed.get("ok")), parsed


def load_active_manifest(integration_root: Path | None = None) -> dict[str, Any] | None:
    root = (integration_root or INTEGRATION_ROOT).resolve()
    manifest_file = root / "active_build.json"
    if not manifest_file.is_file():
        return None
    try:
        data = json.loads(manifest_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


class EngineBackend:
    """Adapter calling a verified staged copy of `wfl_engine.api.dispatch`."""

    is_fixture: bool = False

    def __init__(self, staged_dir: Path, build_id: str, engine_version: str = "unknown") -> None:
        self.staged_dir = Path(staged_dir).resolve()
        self.build_id = build_id
        self.engine_version = engine_version
        self._dispatch_fn = None
        self._load_error: str | None = None
        self._load()

    def _load(self) -> None:
        api_py = self.staged_dir / "wfl_engine" / "api.py"
        if not api_py.is_file():
            self._load_error = f"未找到已验证引擎入口：{api_py}"
            return
        try:
            import importlib
            staged_str = str(self.staged_dir)
            prev_flag = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                # Evict any previously loaded wfl_engine from a different staged build
                existing_pkg = sys.modules.get("wfl_engine")
                if existing_pkg is not None:
                    existing_file = getattr(existing_pkg, "__file__", "") or ""
                    if not str(Path(existing_file).resolve()).startswith(staged_str):
                        for name in [k for k in sys.modules if k == "wfl_engine" or k.startswith("wfl_engine.")]:
                            sys.modules.pop(name, None)
                if staged_str in sys.path:
                    sys.path.remove(staged_str)
                sys.path.insert(0, staged_str)
                importlib.invalidate_caches()
                mod = importlib.import_module("wfl_engine.api")
                fn = getattr(mod, "dispatch", None)
                if not callable(fn):
                    raise ImportError("wfl_engine.api.dispatch is not callable.")
                self._dispatch_fn = fn
            finally:
                sys.dont_write_bytecode = prev_flag
        except Exception as exc:
            self._load_error = f"引擎加载失败：{exc}"

    @classmethod
    def from_active_manifest(cls, integration_root: Path | None = None) -> "EngineBackend | None":
        manifest = load_active_manifest(integration_root)
        if not manifest:
            return None
        staged = Path(str(manifest.get("staged_dir", "")))
        if not staged.is_dir() or not (staged / "wfl_engine" / "api.py").is_file():
            return None
        backend = cls(
            staged_dir=staged,
            build_id=str(manifest.get("build_id", "unknown")),
            engine_version=str(manifest.get("engine_version", "unknown")),
        )
        return backend if backend._load_error is None else None

    def dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        req_id = str(request.get("request_id") or "unknown") if isinstance(request, dict) else "unknown"
        if self._dispatch_fn is None:
            return make_error(req_id, "NO_RESOURCE", self._load_error or "Engine backend unavailable.", retryable=False)
        try:
            clean_req = assert_json_roundtrip(request)
        except ValueError as exc:
            return make_error(req_id, "BAD_REQUEST", f"Request serialization failed: {exc}")
        try:
            raw_reply = self._dispatch_fn(clean_req)
        except Exception as exc:
            return make_error(req_id, "BAD_REQUEST", f"引擎执行异常（{type(exc).__name__}）：{exc}", retryable=False)
        valid, issues = validate_reply(raw_reply, expected_request_id=req_id)
        if not valid:
            return make_error(req_id, "BAD_REQUEST", f"引擎响应不符合 WFL/1.0 契约：{'; '.join(issues)}")
        try:
            return assert_json_roundtrip(raw_reply)
        except ValueError as exc:
            return make_error(req_id, "BAD_REQUEST", f"引擎响应包含非法 JSON 值：{exc}")
