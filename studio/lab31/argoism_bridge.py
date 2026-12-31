"""Isolated local Argoism + Stata 18 + Python analysis bridge for FisherLab expert reports.

Mode (A): Spawns an ephemeral loopback-only Argoism instance under
`V332/studio/runtime/v332/argoism/<safe_tag>/` with zero writes to formal Argoism.
Mode (B) slot: accepts optional `external_url` (loopback only) + `delegate_token`.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
import queue
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]  # .../V332
WORKSPACE_PARENT = ROOT.parent  # .../WeiboFish-Lab
ARGOISM_HOME = Path(os.getenv("FISHERLAB_ARGOISM_HOME", WORKSPACE_PARENT / "Argoism"))
ARGOISM_PKG_ROOT = ARGOISM_HOME / "argoism"
ARGOISM_PY = ARGOISM_PKG_ROOT / ".venv" / "Scripts" / "python.exe"
ARGOISM_API = ARGOISM_PKG_ROOT / "argoism" / "api.py"
STUDIO_PY = ROOT / ".venv" / "Scripts" / "python.exe"
DEFAULT_STATA = Path(r"C:\Program Files\Stata18\StataMP-64.exe")

_SECRET_ENV_SUBSTR = (
    "KEY",
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "AUTH",
    "DEEPSEEK",
    "QWEN",
    "DASHSCOPE",
    "GLM",
    "BIGMODEL",
    "ZHIPU",
    "OPENAI",
    "ANTHROPIC",
    "AZURE",
    "COOKIE",
    "CREDENTIAL",
)
_SAFE_WIN_ENV = (
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "PROCESSOR_IDENTIFIER",
)
_REDACT_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9._-]{10,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{12,}", re.I),
    re.compile(r"[0-9a-f]{32}\.[A-Za-z0-9]{10,}"),
)
_MAX_CODE_LEN = 20_000
_MAX_STDOUT_CHARS = 6_000
_MAX_RESULT_BYTES = 65_536
_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _redact(text: str) -> str:
    out = text or ""
    for pat in _REDACT_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


def _truncate(text: str, limit: int = _MAX_STDOUT_CHARS) -> tuple[str, bool]:
    clean = _redact(text)
    if len(clean) <= limit:
        return clean, False
    head = clean[: limit - 600]
    tail = clean[-500:]
    return head + "\n...[输出已截断]...\n" + tail, True


def _safe_tag(tag: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(tag or "run")).strip("._-")
    return (cleaned or "run")[:64]


def _check_loopback_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "::1"):
        raise ValueError("仅允许连接本机回环 Argoism 服务 (127.0.0.1 / ::1)。")
    return url.rstrip("/")


def _find_stata() -> Path | None:
    env_p = os.getenv("ARGOISM_STATA_EXE")
    candidates = [Path(env_p)] if env_p else []
    candidates.extend(
        [
            DEFAULT_STATA,
            Path(r"C:\Program Files\Stata18\StataSE-64.exe"),
            Path(r"C:\Program Files\Stata18\StataIC-64.exe"),
            Path(r"C:\Program Files\Stata17\StataMP-64.exe"),
        ]
    )
    for cand in candidates:
        if cand.is_file():
            return cand
    found = shutil.which("StataMP-64") or shutil.which("stata-mp")
    return Path(found) if found else None


def _probe_python_pkgs(py_exe: Path) -> dict[str, bool]:
    if not py_exe.is_file():
        return {"pandas": False, "numpy": False}
    try:
        proc = subprocess.run(
            [
                str(py_exe),
                "-B",
                "-c",
                "import importlib.util, json; print(json.dumps({'pandas': importlib.util.find_spec('pandas') is not None, 'numpy': importlib.util.find_spec('numpy') is not None}))",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            env=_stripped_env({}, None),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        pass
    return {"pandas": False, "numpy": False}


def _stripped_env(extra: dict[str, str], temp_dir: Path | None) -> dict[str, str]:
    env: dict[str, str] = {}
    for k in _SAFE_WIN_ENV:
        val = os.environ.get(k)
        if val is not None:
            env[k] = val
    # Keep minimal PATH for Python/Stata/git DLL resolution without leaking tokens.
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    env.update(
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
        PYTHONDONTWRITEBYTECODE="1",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        DVC_NO_ANALYTICS="true",
        GIT_CONFIG_NOSYSTEM="1",
    )
    if temp_dir is not None:
        td = str(temp_dir)
        env["TEMP"] = td
        env["TMP"] = td
        env["TMPDIR"] = td
    for k, v in extra.items():
        env[k] = str(v)
    # Final defense-in-depth scrub.
    for k in list(env):
        ku = k.upper()
        if any(s in ku for s in _SECRET_ENV_SUBSTR):
            env.pop(k, None)
    return env


def probe_environment() -> dict[str, Any]:
    """Read-only probe of local Argoism, Git, Stata 18, and scientific Python runtimes."""
    stata = _find_stata()
    pkgs = _probe_python_pkgs(STUDIO_PY)
    argo_ok = ARGOISM_PY.is_file() and ARGOISM_API.is_file()
    git_ok = shutil.which("git") is not None
    ols_backend = (
        "argoism_stata_runs"
        if (argo_ok and git_ok and stata is not None)
        else ("stata18_direct_fallback" if stata is not None else "unavailable")
    )
    return dict(
        argoism_available=argo_ok,
        argoism_python=str(ARGOISM_PY) if ARGOISM_PY.is_file() else None,
        argoism_api_exists=ARGOISM_API.is_file(),
        git_available=git_ok,
        stata_available=stata is not None,
        stata_exe=str(stata) if stata else None,
        analysis_python=str(STUDIO_PY) if STUDIO_PY.is_file() else None,
        pandas_available=bool(pkgs.get("pandas")),
        numpy_available=bool(pkgs.get("numpy")),
        ols_backend=ols_backend,
        mode_a_isolated=argo_ok,
        mode_b_reserved=True,
        formal_argoism_writes=False,
    )


def _http_json(
    method: str,
    url: str,
    token: str,
    body: dict[str, Any] | None = None,
    idem_key: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    _check_loopback_url(url)
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if idem_key:
        headers["Idempotency-Key"] = idem_key
    raw = None
    if body is not None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=raw, method=method, headers=headers)
    try:
        with _NO_PROXY.open(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace")
            return json.loads(text) if text else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"Argoism HTTP {exc.code} ({method} {urllib.parse.urlsplit(url).path}): {_redact(detail)[:400]}"
        ) from None


def _multipart_upload(
    url: str,
    token: str,
    idem_key: str,
    filename: str,
    payload_bytes: bytes,
    timeout: float = 30.0,
) -> dict[str, Any]:
    _check_loopback_url(url)
    boundary = "----FisherLab" + secrets.token_hex(12)
    safe_name = re.sub(r'[^A-Za-z0-9._-]', "_", filename) or "person_round.csv"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
        f"Content-Type: text/csv; charset=utf-8\r\n\r\n"
    ).encode("utf-8") + payload_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": idem_key,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(body)),
        },
    )
    try:
        with _NO_PROXY.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"Argoism upload HTTP {exc.code}: {_redact(detail)[:400]}"
        ) from None


def _safe_extract_zip(bundle_bytes: bytes, dest: Path) -> dict[str, str]:
    dest.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, str] = {}
    root = dest.resolve()
    with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel = Path(info.filename)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"ZIP 条目路径不安全: {info.filename}")
            target = (root / rel).resolve()
            if root not in target.parents:
                raise ValueError(f"ZIP 条目越界: {info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            data = zf.read(info.filename)
            target.write_bytes(data)
            hashes[rel.as_posix()] = _sha256_bytes(data)
    return hashes


def _read_csv_stats(csv_path: Path) -> dict[str, Any]:
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        cols = list(reader.fieldnames or [])
        rows = list(reader)
    missing = {}
    for col in cols:
        cnt = sum(1 for r in rows if r.get(col, "") == "")
        if cnt:
            missing[col] = cnt
    return dict(rows=len(rows), columns=cols, column_count=len(cols), missing_counts=missing)


def _mean(vals: list[float]) -> float | None:
    return round(sum(vals) / len(vals), 6) if vals else None


def _std(vals: list[float]) -> float | None:
    if len(vals) < 2:
        return None
    m = sum(vals) / len(vals)
    return math.sqrt(sum((v - m) ** 2 for v in vals) / (len(vals) - 1))


def _is_num(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        x = float(val)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _verify_json_value(obj: Any) -> Any:
    if isinstance(obj, float):
        return None if not math.isfinite(obj) else obj
    if isinstance(obj, dict):
        return {str(k): _verify_json_value(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_verify_json_value(v) for v in obj]
    return obj


def _parse_csv_preview(path: Path, max_rows: int = 20) -> dict[str, Any]:
    with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader, [])
        rows = []
        total = 0
        for row in reader:
            total += 1
            if len(rows) < max_rows:
                rows.append(row)
    return dict(file=path.name, columns=header, rows=rows, total_rows=total, truncated=total > max_rows)


class IsolatedArgoismSession:
    """Ephemeral isolated loopback Argoism instance + Stata 18 & Python sandboxes."""

    def __init__(
        self,
        runtime_root: Path,
        tag: str,
        bundle_bytes: bytes,
        study_data: dict[str, Any],
        *,
        external_url: str | None = None,
        delegate_token: str | None = None,
        startup_timeout: float = 25.0,
        enable_host: bool = True,
        snapshot_only: bool = False,
    ):
        self.snapshot_only = snapshot_only
        self.runtime_root = Path(runtime_root).resolve()
        # Guardrail: never allow targeting Argoism formal directory.
        formal_root = ARGOISM_HOME.resolve()
        if formal_root == self.runtime_root or formal_root in self.runtime_root.parents:
            raise ValueError("禁止在正式 Argoism 工作区目录下创建隔离实例。")
        self.tag = _safe_tag(tag)
        self.work_dir = (self.runtime_root / f"{self.tag}-{secrets.token_hex(4)}").resolve()
        if self.runtime_root not in self.work_dir.parents:
            raise ValueError("隔离目录路径越界。")
        self.instance_dir = self.work_dir / "instance"
        self.data_dir = self.work_dir / "sandbox" / "data"
        self.runs_dir = self.work_dir / "sandbox" / "runs"
        self.instance_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)

        self.study_data = study_data
        self.env_info = probe_environment()
        self.input_hashes = _safe_extract_zip(bundle_bytes, self.data_dir)
        self.csv_files = sorted(
            p.name for p in self.data_dir.glob("*.csv") if p.is_file()
        )
        self.bundle_digest = _sha256_bytes(bundle_bytes)
        self.receipts: list[dict[str, Any]] = []
        self._proc: subprocess.Popen[str] | None = None
        self._base_url: str | None = None
        self._token: str = ""
        self._mode = "external" if external_url else "isolated"
        self.dataset_id: str | None = None
        self.snapshot_id: str | None = None
        self.dictionary_hash: str | None = None
        self.manifest_hash: str | None = None
        self.session_id: str | None = None
        self.grant_id: str | None = None
        self.snapshot_columns: list[dict[str, Any]] = []
        self.argoism_warnings: list[str] = []

        if external_url:
            if not delegate_token:
                raise ValueError("外部回环 Argoism 模式需要 delegate_token。")
            self._base_url = _check_loopback_url(external_url)
            self._token = delegate_token
            self._attach_and_import()
        elif enable_host and self.env_info["argoism_available"]:
            try:
                self._start_isolated(startup_timeout)
                self._attach_and_import()
            except Exception as exc:
                if not self.snapshot_only:
                    self.close()
                    raise
                self.snapshot_id=None
                self.argoism_warnings.append("隔离托管未完成，继续使用已校验的本地输入和 Stata。"+type(exc).__name__)
        else:
            self.argoism_warnings.append("未使用 Argoism 托管，仅在本机复算。")

    def __enter__(self) -> "IsolatedArgoismSession":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _start_isolated(self, timeout: float) -> None:
        base_path = os.environ.get("PATH", "")
        argo_scripts = str(ARGOISM_PY.parent)
        merged_path = argo_scripts + (os.pathsep + base_path if base_path else "")
        iso_home = self.work_dir / "iso_home"
        iso_tmp = self.work_dir / "tmp"
        iso_pd = iso_home / "programdata"
        iso_site = iso_home / "dvc_site_cache"
        for d in (iso_home / "local", iso_home / "roaming", iso_tmp, iso_pd, iso_site):
            d.mkdir(parents=True, exist_ok=True)
        (iso_home/".gitconfig").write_text("[user]\n name = FisherLab local sandbox\n email = sandbox@localhost.invalid\n[core]\n longpaths = true\n",encoding="utf8")
        env = _stripped_env(
            {
                "PYTHONPATH": str(ARGOISM_PKG_ROOT),
                "ARGOISM_STATA_TIMEOUT_SECONDS": "60",
                "PATH": merged_path,
                "HOME": str(iso_home),
                "USERPROFILE": str(iso_home),
                "LOCALAPPDATA": str(iso_home / "local"),
                "APPDATA": str(iso_home / "roaming"),
                "PROGRAMDATA": str(iso_pd),
                "ALLUSERSPROFILE": str(iso_pd),
                "DVC_SITE_CACHE_DIR": str(iso_site),
                "HOMEDRIVE": os.environ.get("HOMEDRIVE", "C:"),
                "HOMEPATH": os.environ.get("HOMEPATH", "\\"),
                "SYSTEMDRIVE": os.environ.get("SYSTEMDRIVE", "C:"),
                "USERNAME": "fisherlab_sandbox",
            },
            iso_tmp,
        )
        if self.env_info.get("stata_exe"):
            env["ARGOISM_STATA_EXE"] = str(self.env_info["stata_exe"])
        cmd = [
            str(ARGOISM_PY),
            "-B",
            "-m",
            "argoism",
            "serve",
            "--instance",
            str(self.instance_dir),
            "--port",
            "0",
        ]
        self._proc = subprocess.Popen(
            cmd,
            cwd=str(self.work_dir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        lines: queue.Queue[str] = queue.Queue()

        def _reader():
            assert self._proc and self._proc.stdout
            for line in self._proc.stdout:
                lines.put(line.rstrip("\r\n"))

        threading.Thread(target=_reader, daemon=True).start()
        deadline = time.monotonic() + timeout
        port_pat = re.compile(r"http://127\.0\.0\.1:(\d+)")
        collected: list[str] = []
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError(
                    "隔离 Argoism 启动失败: " + " | ".join(collected[-8:])
                )
            try:
                line = lines.get(timeout=0.2)
                collected.append(_redact(line))
                match = port_pat.search(line)
                if match:
                    self._base_url = f"http://127.0.0.1:{match.group(1)}"
                    break
            except queue.Empty:
                pass
        if not self._base_url:
            self.close()
            raise RuntimeError("等待隔离 Argoism 端口超时。")
        token_path = self.instance_dir / "owner.token"
        t_end = time.monotonic() + 5.0
        while not token_path.is_file() and time.monotonic() < t_end:
            time.sleep(0.1)
        if not token_path.is_file():
            self.close()
            raise RuntimeError("未找到隔离 Argoism owner.token。")
        self._token = token_path.read_text(encoding="utf-8").strip()

    def _api(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        idem_key: str | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        assert self._base_url
        return _http_json(
            method,
            f"{self._base_url}{path}",
            self._token,
            body=body,
            idem_key=idem_key,
            timeout=timeout,
        )

    def _attach_and_import(self) -> None:
        if self._mode == "isolated":
            self._api(
                "POST",
                "/api/v1/spaces/init",
                body={"space_name": f"FisherLab 隔离分析空间 {self.tag}"},
                idem_key=f"init-{self.tag}-{secrets.token_hex(4)}",
            )
        # Ensure Argoism knows the local Stata binary if available.
        if self._mode == "isolated" and self.env_info.get("stata_exe"):
            try:
                self._api(
                    "POST",
                    "/api/v1/stata/configuration",
                    body={"executable": str(self.env_info["stata_exe"])},
                    idem_key=f"stata-{secrets.token_hex(4)}",
                )
            except Exception as exc:
                self.argoism_warnings.append(f"Argoism Stata 配置提示: {exc}")
        me = self._api("GET", "/api/v1/identity")
        principal_id = me["principal_id"]

        pr_path = self.data_dir / "person_round.csv"
        if not pr_path.is_file():
            raise RuntimeError("导出包缺少 person_round.csv。")
        pr_bytes = pr_path.read_bytes()
        assert self._base_url
        staged = _multipart_upload(
            f"{self._base_url}/api/v1/uploads/stage?access_tier=A0&synthetic=true",
            self._token,
            f"stage-{self.tag}-{secrets.token_hex(4)}",
            "person_round.csv",
            pr_bytes,
        )
        file_token = staged.get("file_token") or staged.get("token")
        if not file_token:
            raise RuntimeError(f"Argoism 上传未返回 file_token: {staged}")

        spec_path = self.data_dir / "argoism_import.json"
        if spec_path.is_file():
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
        else:
            spec = {
                "name": f"FisherLab {self.tag} person_round",
                "data_layer": "D1",
                "access_tier": "A0",
                "synthetic": True,
                "grain": "panel",
                "key_spec": {"key_fields": ["experiment_id", "branch_id", "person_id", "round"]},
                "columns_meta": {},
                "source_note": "FisherLab isolated local synthetic snapshot",
            }
        spec["file_token"] = file_token
        spec["access_tier"] = "A0"
        spec["synthetic"] = True
        spec["name"] = f"FL-{self.tag}"[:180]
        imported = self._api(
            "POST",
            "/api/v1/datasets/import",
            body=spec,
            idem_key=f"imp-{self.tag}-{secrets.token_hex(4)}",
        )
        self.dataset_id = imported.get("dataset_id")
        self.snapshot_id = imported.get("snapshot_id")
        self.manifest_hash = imported.get("manifest_hash")
        self.dictionary_hash = imported.get("dictionary_hash")
        if not (self.dataset_id and self.snapshot_id):
            raise RuntimeError(f"Argoism 导入返回缺少 ID: {imported}")

        snap = self._api("GET", f"/api/v1/snapshots/{self.snapshot_id}")
        manifest = snap.get("manifest") or snap
        cols = manifest.get("columns") or []
        self.snapshot_columns = cols
        self.dictionary_hash = self.dictionary_hash or manifest.get("dictionary_hash")
        self.manifest_hash = self.manifest_hash or snap.get("manifest_hash")
        col_names = [c["physical_name"] for c in cols if c.get("physical_name")][:160]
        if not col_names:
            with pr_path.open("r", encoding="utf-8", newline="") as fh:
                col_names = list(csv.DictReader(fh).fieldnames or [])[:160]

        if self.snapshot_only:
            self.env_info["ols_backend"]="stata18_direct_fallback" if self.env_info.get("stata_available") else "unavailable"
            return
        expires = (
            dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)
        ).isoformat().replace("+00:00", "Z")
        try:
            sess = self._api(
                "POST",
                "/api/v1/sessions",
                body={
                    "bindings": [{"dataset_id": self.dataset_id, "snapshot_id": self.snapshot_id}],
                    "purpose": f"FisherLab expert report analysis {self.tag}"[:200],
                    "exploration_execution_policy": "auto_run_trusted_a0",
                },
                idem_key=f"sess-{secrets.token_hex(4)}",
            )
            self.session_id = sess["session_id"]
            selector = {
                "schema_version": 1,
                "type": "table",
                "columns": col_names,
                "key_filters": [],
                "purpose": f"FisherLab expert report analysis {self.tag}"[:200],
                "destination": "local",
            }
            grant = self._api(
                "POST",
                "/api/v1/grants",
                body={
                    "principal_id": principal_id,
                    "session_id": self.session_id,
                    "snapshot_id": self.snapshot_id,
                    "capability": "compute",
                    "selector": selector,
                    "purpose": selector["purpose"],
                    "destination": "local",
                    "expires_at": expires,
                },
                idem_key=f"grant-{secrets.token_hex(4)}",
            )
            self.grant_id = grant["grant_id"]
        except RuntimeError as exc:
            if "GIT_UNAVAILABLE" in str(exc):
                self.session_id = None
                self.grant_id = None
                self.argoism_warnings.append(
                    "本机未检测到 Git，Argoism /sessions 与 /stata/runs 暂不可用；快照托管仍由隔离 Argoism 承担，stata_ols_cluster 将直接调用本机 Stata 18 按完全相同的 ols_cluster_v1 模板复算。"
                )
            else:
                raise

    def _new_receipt_id(self) -> str:
        return f"R{len(self.receipts) + 1}"

    def _record_receipt(
        self,
        *,
        tool: str,
        purpose: str,
        status: str,
        code: str = "",
        data: Any = None,
        stdout: str = "",
        warnings: list[str] | None = None,
        elapsed_ms: int = 0,
        run_id: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clipped, truncated = _truncate(stdout)
        rec = dict(
            receipt_id=self._new_receipt_id(),
            tool=tool,
            purpose=str(purpose or tool)[:200],
            status=status,
            code_sha256=_sha256_bytes(code.encode("utf-8")) if code else None,
            code_preview=_redact(code)[:4000] if code else "",
            input_hash=self.input_hashes.get("person_round.csv", self.bundle_digest),
            bundle_digest=self.bundle_digest,
            argoism_snapshot_id=self.snapshot_id,
            dataset_id=self.dataset_id,
            run_id=run_id,
            data=_verify_json_value(data),
            stdout=clipped,
            truncated=truncated,
            warnings=list(warnings or []),
            elapsed_ms=int(elapsed_ms),
        )
        if extra:
            rec.update(extra)
        self.receipts.append(rec)
        return rec

    def _verify_data_hashes(self, copy_dir: Path | None = None) -> list[str]:
        issues = []
        for rel, expected in self.input_hashes.items():
            p = self.data_dir / rel
            if not p.is_file() or _sha256_file(p) != expected:
                issues.append(f"原始只读快照被修改: {rel}")
        if copy_dir is not None:
            for name in self.csv_files:
                expected = self.input_hashes.get(name)
                p = copy_dir / name
                if expected and (not p.is_file() or _sha256_file(p) != expected):
                    issues.append(f"沙箱输入 CSV 副本被改动: {name}")
        return issues

    def manifest_summary(self) -> dict[str, Any]:
        return dict(
            mode=self._mode,
            argoism_connected=bool(self.snapshot_id),
            dataset_id=self.dataset_id,
            snapshot_id=self.snapshot_id,
            dictionary_hash=self.dictionary_hash,
            manifest_hash=self.manifest_hash,
            bundle_digest=self.bundle_digest,
            csv_files=self.csv_files,
            input_hashes={k: v for k, v in self.input_hashes.items() if k.endswith(".csv")},
            formal_argoism_writes=False,
            environment=self.env_info,
            warnings=self.argoism_warnings,
        )

    def describe_panel(self, purpose: str = "描述面板结构、变量类型与缺失情况") -> dict[str, Any]:
        t0 = time.monotonic()
        warnings = list(self.argoism_warnings)
        argo_meta = None
        if self.snapshot_id and self._base_url:
            try:
                snap = self._api("GET", f"/api/v1/snapshots/{self.snapshot_id}")
                dic = self._api("GET", f"/api/v1/snapshots/{self.snapshot_id}/stata-dictionary")
                argo_meta = dict(
                    snapshot_id=self.snapshot_id,
                    dataset_id=self.dataset_id,
                    manifest_hash=snap.get("manifest_hash"),
                    dictionary_hash=self.dictionary_hash,
                    column_count=len(self.snapshot_columns),
                    stata_dictionary_entries=len(dic.get("entries") or dic.get("variables") or []),
                )
            except Exception as exc:
                warnings.append(f"读取 Argoism 快照元数据提示: {exc}")
        tables = {}
        for name in self.csv_files:
            tables[name] = _read_csv_stats(self.data_dir / name)
        numeric_cols = [
            c["physical_name"]
            for c in self.snapshot_columns
            if c.get("physical_type") in ("integer", "decimal", "float")
        ]
        all_cols = [c["physical_name"] for c in self.snapshot_columns]
        if not all_cols and "person_round.csv" in tables:
            all_cols = tables["person_round.csv"]["columns"]
        # Infer numeric columns from CSV when Argoism is unavailable.
        if not numeric_cols and "person_round.csv" in tables:
            with (self.data_dir / "person_round.csv").open("r", encoding="utf-8", newline="") as fh:
                sample_rows = [row for _, row in zip(range(30), csv.DictReader(fh))]
            for col in all_cols:
                vals = [r.get(col, "") for r in sample_rows if r.get(col, "") != ""]
                if vals and all(_is_num(v) is not None for v in vals):
                    numeric_cols.append(col)
        data = dict(
            argoism=argo_meta,
            csv_files=self.csv_files,
            tables=tables,
            numeric_columns=numeric_cols,
            person_round_columns=all_cols,
            key_fields=["experiment_id", "branch_id", "person_id", "round"],
        )
        return self._record_receipt(
            tool="describe_panel",
            purpose=purpose,
            status="ok",
            data=data,
            stdout=json.dumps(
                {
                    "person_round_rows": tables.get("person_round.csv", {}).get("rows"),
                    "csv_files": self.csv_files,
                    "argoism_snapshot_id": self.snapshot_id,
                    "numeric_columns": numeric_cols[:40],
                },
                ensure_ascii=False,
            ),
            warnings=warnings,
            elapsed_ms=int((time.monotonic() - t0) * 1000),
        )

    def mechanism_diagnostics(self, purpose: str = "确定性机制、基线平衡、污染与子组诊断") -> dict[str, Any]:
        t0 = time.monotonic()
        st = self.study_data
        pr_path = self.data_dir / "person_round.csv"
        rows: list[dict[str, str]] = []
        if pr_path.is_file():
            with pr_path.open("r", encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
        # Baseline (round=0) balance SMD between treatment and control when random design.
        r0 = [r for r in rows if r.get("round") == "0"]
        balance = {}
        if st.get("plan", {}).get("design") == "random" and r0:
            for col in ("attitude_bp", "trust_bp", "y"):
                t_vals = [x for r in r0 if r.get("assignment") == "treatment" and (x := _is_num(r.get(col))) is not None]
                c_vals = [x for r in r0 if r.get("assignment") == "control" and (x := _is_num(r.get(col))) is not None]
                mt, mc = _mean(t_vals), _mean(c_vals)
                sd_t, sd_c = _std(t_vals), _std(c_vals)
                smd = None
                if mt is not None and mc is not None and sd_t is not None and sd_c is not None:
                    pooled = math.sqrt((sd_t ** 2 + sd_c ** 2) / 2)
                    smd = round((mt - mc) / pooled, 4) if pooled > 0 else 0.0
                balance[col] = dict(
                    treatment_n=len(t_vals),
                    treatment_mean=mt,
                    control_n=len(c_vals),
                    control_mean=mc,
                    smd=smd,
                )
        series = st.get("series") or []
        first = series[0] if series else {}
        last = series[-1] if series else {}
        ctrl_n = (last.get("control") or {}).get("n") or 0
        leak = last.get("leak") or 0
        total_ctrl_pop = sum(1 for r in r0 if r.get("assignment") == "control") or ctrl_n
        contam_rate = round(leak / total_ctrl_pop, 4) if total_ctrl_pop and st.get("plan", {}).get("design") == "random" else None
        pub_v = (last.get("public") or {}).get("value")
        priv_v = (last.get("private") or {}).get("value")
        spiral_gap = round(pub_v - priv_v, 6) if pub_v is not None and priv_v is not None else None
        diff_tc = None
        if (last.get("treatment") or {}).get("n") and (last.get("control") or {}).get("n"):
            diff_tc = round(last["treatment"]["value"] - last["control"]["value"], 6)
        data = dict(
            experiment_id=st.get("x"),
            branch_id=st.get("b"),
            mode=st.get("mode"),
            seed=st.get("seed"),
            n_agents=st.get("n"),
            cutoff_round=st.get("r"),
            design=(st.get("plan") or {}).get("design"),
            primary_indicator=(st.get("plan") or {}).get("primary"),
            intervention_round=(st.get("plan") or {}).get("at"),
            mechanisms=[m.get("id") for m in (st.get("plans") or [])],
            baseline_balance_smd=balance,
            final_round=dict(
                all=last.get("all"),
                treatment=last.get("treatment"),
                control=last.get("control"),
                treatment_minus_control=diff_tc,
                leak_count=leak,
                control_contamination_rate=contam_rate,
                spoken=last.get("spoken"),
                ever_expressed=last.get("ever"),
                public_support=last.get("public"),
                private_support=last.get("private"),
                public_minus_private=spiral_gap,
                fixed_zealots=last.get("fixed"),
                attitude_hist_baseline=first.get("hist"),
                attitude_hist_final=last.get("hist"),
                distance_baseline=first.get("distance"),
                distance_final=last.get("distance"),
            ),
            two_step=dict(
                path_count=st.get("path_count", 0),
                social_edges_with_upstream=st.get("edges", 0),
                max_depth=st.get("max_depth", 0),
            ),
            sources=st.get("sources") or {},
            surveys=st.get("surveys") or [],
            subgroups=st.get("groups") or {},
            authorized_interviews_count=len(st.get("interviews") or []),
            round_receipts=st.get("round_receipts") or [],
        )
        return self._record_receipt(
            tool="mechanism_diagnostics",
            purpose=purpose,
            status="ok",
            data=data,
            stdout=json.dumps(
                {
                    "n_agents": data["n_agents"],
                    "cutoff_round": data["cutoff_round"],
                    "design": data["design"],
                    "treatment_minus_control": diff_tc,
                    "control_contamination_rate": contam_rate,
                    "public_minus_private": spiral_gap,
                    "baseline_balance_smd": balance,
                    "subgroup_count": len(data["subgroups"]),
                },
                ensure_ascii=False,
            ),
            elapsed_ms=int((time.monotonic() - t0) * 1000),
        )

    def stata_ols_cluster(
        self,
        outcome: str,
        predictor: str,
        cluster: str = "community_id",
        round_filter: int | None = None,
        purpose: str = "Stata 聚类 OLS 回归 (ols_cluster_v1)",
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        col_names = [c["physical_name"] for c in self.snapshot_columns][:160]
        if not col_names:
            pr_path = self.data_dir / "person_round.csv"
            if pr_path.is_file():
                with pr_path.open("r", encoding="utf-8", newline="") as fh:
                    col_names = list(csv.DictReader(fh).fieldnames or [])[:160]
        for nm in (outcome, predictor, cluster):
            if nm not in col_names:
                return self._record_receipt(
                    tool="stata_ols_cluster",
                    purpose=purpose,
                    status="error",
                    warnings=[f"变量不存在于快照中: {nm}"],
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                )
        key_filters = []
        if round_filter is not None:
            key_filters.append({"field": "round", "operator": "eq", "value": int(round_filter)})

        # Preferred path: real Argoism /api/v1/stata/preview -> /api/v1/stata/runs.
        if self._base_url and self.snapshot_id and self.session_id and self.grant_id:
            body = {
                "session_id": self.session_id,
                "grant_id": self.grant_id,
                "snapshot_id": self.snapshot_id,
                "selector": {
                    "schema_version": 1,
                    "type": "table",
                    "columns": col_names,
                    "key_filters": key_filters,
                    "purpose": f"FisherLab expert report analysis {self.tag}"[:200],
                    "destination": "local",
                },
                "mode": "exploration",
                "template": "ols_cluster_v1",
                "outcome": outcome,
                "predictor": predictor,
                "cluster": cluster,
            }
            try:
                prev = self._api("POST", "/api/v1/stata/preview", body=body, timeout=30.0)
                do_file = prev.get("do_file", "")
                run_body = {**body, "expected_preview_hash": prev["preview_hash"]}
                started = self._api(
                    "POST",
                    "/api/v1/stata/runs",
                    body=run_body,
                    idem_key=f"stata-run-{secrets.token_hex(6)}",
                    timeout=60.0,
                )
                run_id = started["run_id"]
                deadline = time.monotonic() + 75.0
                state = started.get("state")
                run_info = started
                while state not in ("succeeded", "failed", "canceled", "cancelled", "rejected") and time.monotonic() < deadline:
                    time.sleep(0.4)
                    run_info = self._api("GET", f"/api/v1/runs/{run_id}", timeout=20.0)
                    state = run_info.get("state")
                if state != "succeeded":
                    return self._record_receipt(
                        tool="stata_ols_cluster",
                        purpose=purpose,
                        status="error",
                        code=do_file,
                        run_id=run_id,
                        warnings=[f"Argoism Stata 任务状态: {state}", str(run_info.get("failure") or run_info.get("message") or "")[:300]],
                        elapsed_ms=int((time.monotonic() - t0) * 1000),
                    )
                res = self._api("GET", f"/api/v1/runs/{run_id}/results", timeout=20.0)
                def estimate(node):
                    if isinstance(node,dict) and node.get("status")=="estimated" and node.get("template")=="ols_cluster_v1":
                        return node
                    for item in node.values() if isinstance(node,dict) else node if isinstance(node,list) else ():
                        found=estimate(item)
                        if found:return found
                native=estimate(res)
                if not native:raise ValueError("未返回可验证的模板估计。")
                def term(name):
                    t=next(x for x in native["terms"] if x["name"]==name)
                    return dict(name=name,coef=t["coefficient"],se=t["std_error"],p=t["p_value"])
                result_obj=dict(template="ols_cluster_v1",n=native["observations"],n_clusters=native["clusters"],
                    intercept=term("_cons"),predictor=term(predictor),snapshot_id=self.snapshot_id,
                    sample_keys_sha256=native["sample_keys_sha256"])
                return self._record_receipt(
                    tool="stata_ols_cluster",
                    purpose=purpose,
                    status="ok",
                    code=do_file,
                    run_id=run_id,
                    data=dict(
                        engine="argoism_stata_runs",
                        template="ols_cluster_v1",
                        outcome=outcome,
                        predictor=predictor,
                        cluster=cluster,
                        round_filter=round_filter,
                        preview_hash=prev.get("preview_hash"),
                        result=result_obj,
                    ),
                    stdout=json.dumps(result_obj, ensure_ascii=False),
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                    extra={"preview_hash": prev.get("preview_hash"), "engine": "argoism_stata_runs"},
                )
            except Exception as exc:
                return self._record_receipt(
                    tool="stata_ols_cluster",
                    purpose=purpose,
                    status="error",
                    warnings=[_redact(str(exc))[:400]],
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                )

        # Fallback path when Git is unavailable on host: execute the exact same ols_cluster_v1 template in Stata 18.
        stata_exe = self.env_info.get("stata_exe")
        if not stata_exe:
            return self._record_receipt(
                tool="stata_ols_cluster",
                purpose=purpose,
                status="error",
                warnings=["本机既无可用的 Git-backed Argoism /stata/runs，也未检测到 Stata 18。"],
                elapsed_ms=int((time.monotonic() - t0) * 1000),
            )
        pr_path = self.data_dir / "person_round.csv"
        with pr_path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            norm_rows = []
            group_codes: dict[str, int] = {}
            for i, row in enumerate(reader, start=1):
                if round_filter is not None and row.get("round") != str(int(round_filter)):
                    continue
                yv = _is_num(row.get(outcome))
                xv = _is_num(row.get(predictor))
                cv = row.get(cluster, "")
                cid = "." if cv == "" else str(group_codes.setdefault(cv, len(group_codes) + 1))
                norm_rows.append(
                    (i, "." if yv is None else format(yv, ".17g"), "." if xv is None else format(xv, ".17g"), cid)
                )
        run_dir = self._prepare_run_dir("ols")
        input_buf = io.StringIO(newline="")
        wr = csv.writer(input_buf)
        wr.writerow(["row_id", "y", "x", "cluster_id"])
        wr.writerows(norm_rows)
        input_bytes = input_buf.getvalue().encode("utf-8")
        (run_dir / "input.csv").write_bytes(input_bytes)
        do_file = (
            "version 16.0\n"
            "set more off\n"
            "quietly import delimited using input.csv, varnames(1) numericcols(1/4) asdouble\n"
            "quietly count if !missing(y, x, cluster_id)\n"
            "if r(N) <= 2 exit 2001\n"
            "quietly summarize x if !missing(y, x, cluster_id), meanonly\n"
            "if r(min) == r(max) exit 459\n"
            "quietly regress y x, vce(cluster cluster_id)\n"
            "if e(df_m) != 1 | e(N_clust) < 2 exit 459\n"
            "tempvar estimation_sample\n"
            "quietly generate byte `estimation_sample' = e(sample)\n"
            "file open model using model.tsv, write text\n"
            "file write model %21.0f (e(N)) _n %21.0f (e(N_clust)) _n\n"
            "foreach term in _cons x {\n"
            "    local pvalue = cond(_se[`term']>0, 2*ttail(e(df_r), abs(_b[`term']/_se[`term'])), .)\n"
            "    file write model %24.17g (_b[`term']) _n %24.17g (_se[`term']) _n %24.17g (`pvalue') _n\n"
            "}\n"
            "file close model\n"
            "quietly export delimited row_id if `estimation_sample' using sample.csv, novarnames\n"
        )
        nonce = secrets.token_hex(12)
        (run_dir / "analysis.do").write_text(do_file, encoding="utf-8")
        wrapper = (
            "version 18\nset more off\ncapture noisily do \"analysis.do\"\n"
            "local __fl_rc = _rc\ncapture file close __fl_done\n"
            "file open __fl_done using \"done.txt\", write text replace\n"
            f"file write __fl_done \"{nonce}\" _n \"`__fl_rc'\" _n\n"
            "file close __fl_done\nexit, clear\n"
        )
        (run_dir / "job.do").write_text(wrapper, encoding="utf-8")
        env = _stripped_env({}, run_dir)
        warnings = []
        if not self.env_info.get("git_available"):
            warnings.append("本机未检测到 Git，已改用本机 Stata 18 直接运行与 Argoism 完全一致的 ols_cluster_v1 模板（快照仍由隔离 Argoism 托管）。")
        try:
            subprocess.run(
                [str(stata_exe), "/e", "do", "job.do"],
                cwd=str(run_dir),
                env=env,
                capture_output=True,
                timeout=60,
            )
            done_path = run_dir / "done.txt"
            model_path = run_dir / "model.tsv"
            if not done_path.is_file() or not model_path.is_file():
                log_p = run_dir / "job.log"
                log_txt = log_p.read_text(encoding="utf-8", errors="replace") if log_p.is_file() else ""
                rc_line = done_path.read_text(encoding="utf-8", errors="replace").splitlines() if done_path.is_file() else []
                return self._record_receipt(
                    tool="stata_ols_cluster",
                    purpose=purpose,
                    status="error",
                    code=do_file,
                    stdout=log_txt,
                    warnings=warnings + [f"Stata 执行未生成 model.tsv (rc={rc_line[1] if len(rc_line) > 1 else 'unknown'})"],
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                    extra={"engine": "stata18_direct_ols_cluster_v1"},
                )
            lines = [ln.strip() for ln in model_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            n_obs = int(float(lines[0]))
            n_clust = int(float(lines[1]))
            def _opt_float(s: str) -> float | None:
                return None if s in (".", "") else float(s)
            result_obj = dict(
                template="ols_cluster_v1",
                n=n_obs,
                n_clusters=n_clust,
                intercept=dict(coef=_opt_float(lines[2]), se=_opt_float(lines[3]), p=_opt_float(lines[4])),
                predictor=dict(name=predictor, coef=_opt_float(lines[5]), se=_opt_float(lines[6]), p=_opt_float(lines[7])),
                prepared_sha256=_sha256_bytes(input_bytes),
                snapshot_id=self.snapshot_id,
            )
            return self._record_receipt(
                tool="stata_ols_cluster",
                purpose=purpose,
                status="ok",
                code=do_file,
                data=dict(
                    engine="stata18_direct_ols_cluster_v1",
                    template="ols_cluster_v1",
                    outcome=outcome,
                    predictor=predictor,
                    cluster=cluster,
                    round_filter=round_filter,
                    result=result_obj,
                ),
                stdout=json.dumps(result_obj, ensure_ascii=False),
                warnings=warnings,
                elapsed_ms=int((time.monotonic() - t0) * 1000),
                extra={"engine": "stata18_direct_ols_cluster_v1", "prepared_sha256": result_obj["prepared_sha256"]},
            )
        except Exception as exc:
            return self._record_receipt(
                tool="stata_ols_cluster",
                purpose=purpose,
                status="error",
                code=do_file,
                warnings=warnings + [_redact(str(exc))[:300]],
                elapsed_ms=int((time.monotonic() - t0) * 1000),
                extra={"engine": "stata18_direct_ols_cluster_v1"},
            )

    def _prepare_run_dir(self, prefix: str) -> Path:
        run_dir = (self.runs_dir / f"{prefix}-{secrets.token_hex(4)}").resolve()
        if self.runs_dir.resolve() not in run_dir.parents:
            raise ValueError("沙箱运行目录越界。")
        run_dir.mkdir(parents=True, exist_ok=True)
        for name in self.csv_files:
            shutil.copy2(self.data_dir / name, run_dir / name)
        return run_dir

    def run_stata_do(
        self,
        code: str,
        purpose: str = "自定义 Stata 18 分析脚本",
        timeout: int = 60,
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        stata_exe = self.env_info.get("stata_exe")
        if not stata_exe:
            return self._record_receipt(
                tool="run_stata_do",
                purpose=purpose,
                status="error",
                code=str(code or ""),
                warnings=["本机未检测到 Stata 18 可执行文件。"],
                elapsed_ms=int((time.monotonic() - t0) * 1000),
            )
        code = str(code or "")
        if not code.strip() or len(code) > _MAX_CODE_LEN:
            return self._record_receipt(
                tool="run_stata_do",
                purpose=purpose,
                status="error",
                code=code,
                warnings=[f"Stata 代码长度须在 1–{_MAX_CODE_LEN} 字符之间。"],
                elapsed_ms=int((time.monotonic() - t0) * 1000),
            )
        timeout = max(5, min(int(timeout or 60), 60))
        run_dir = self._prepare_run_dir("stata")
        nonce = secrets.token_hex(12)
        user_do = run_dir / "user_analysis.do"
        user_do.write_text(code, encoding="utf-8")
        wrapper = (
            "version 18\n"
            "set more off\n"
            "capture noisily do \"user_analysis.do\"\n"
            "local __fl_rc = _rc\n"
            "capture file close __fl_done\n"
            "file open __fl_done using \"done.txt\", write text replace\n"
            f"file write __fl_done \"{nonce}\" _n \"`__fl_rc'\" _n\n"
            "file close __fl_done\n"
            "exit, clear\n"
        )
        wrapper_path = run_dir / "job.do"
        wrapper_path.write_text(wrapper, encoding="utf-8")
        env = _stripped_env({}, run_dir)
        warnings: list[str] = []
        status = "ok"
        rc_val = None
        try:
            proc = subprocess.run(
                [str(stata_exe), "/e", "do", "job.do"],
                cwd=str(run_dir),
                env=env,
                capture_output=True,
                timeout=timeout,
            )
            done_path = run_dir / "done.txt"
            if done_path.is_file():
                parts = done_path.read_text(encoding="utf-8", errors="replace").splitlines()
                if parts and parts[0].strip() == nonce:
                    rc_val = int(parts[1].strip()) if len(parts) > 1 and parts[1].strip().lstrip("-").isdigit() else 0
                    if rc_val != 0:
                        status = "error"
                        warnings.append(f"Stata 返回错误码 r({rc_val})")
                else:
                    status = "error"
                    warnings.append("Stata 完成令牌不匹配。")
            else:
                status = "error"
                warnings.append(f"Stata 未生成完成标记 (process rc={proc.returncode})。")
        except subprocess.TimeoutExpired:
            status = "timeout"
            warnings.append(f"Stata 执行超过 {timeout} 秒已终止。")
        except Exception as exc:
            status = "error"
            warnings.append(_redact(str(exc))[:300])

        log_text = ""
        log_path = run_dir / "job.log"
        if log_path.is_file():
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
        else:
            alt_log = run_dir / "user_analysis.log"
            if alt_log.is_file():
                log_text = alt_log.read_text(encoding="utf-8", errors="replace")

        data_out: dict[str, Any] = {"stata_rc": rc_val, "files_created": []}
        res_json = run_dir / "result.json"
        if res_json.is_file() and res_json.stat().st_size <= _MAX_RESULT_BYTES:
            try:
                data_out["result_json"] = json.loads(res_json.read_text(encoding="utf-8", errors="replace"))
            except ValueError:
                warnings.append("result.json 不是合法 JSON。")
        out_csvs = []
        for p in sorted(run_dir.glob("*.csv")):
            if p.name in self.csv_files:
                continue
            if p.stat().st_size <= _MAX_RESULT_BYTES:
                data_out["files_created"].append(p.name)
                out_csvs.append(_parse_csv_preview(p))
        if out_csvs:
            data_out["csv_outputs"] = out_csvs

        hash_issues = self._verify_data_hashes(run_dir)
        if hash_issues:
            status = "error"
            warnings.extend(hash_issues)
        return self._record_receipt(
            tool="run_stata_do",
            purpose=purpose,
            status=status,
            code=code,
            data=data_out,
            stdout=log_text,
            warnings=warnings,
            elapsed_ms=int((time.monotonic() - t0) * 1000),
            extra={"input_hashes_verified": not hash_issues},
        )

    def run_python_analysis(
        self,
        code: str,
        purpose: str = "自定义 Python 统计分析脚本",
        timeout: int = 45,
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        py_exe = STUDIO_PY if STUDIO_PY.is_file() else Path(os.sys.executable)
        code = str(code or "")
        if not code.strip() or len(code) > _MAX_CODE_LEN:
            return self._record_receipt(
                tool="run_python_analysis",
                purpose=purpose,
                status="error",
                code=code,
                warnings=[f"Python 代码长度须在 1–{_MAX_CODE_LEN} 字符之间。"],
                elapsed_ms=int((time.monotonic() - t0) * 1000),
            )
        timeout = max(5, min(int(timeout or 45), 45))
        run_dir = self._prepare_run_dir("py")
        script_path = run_dir / "analysis.py"
        script_path.write_text(code, encoding="utf-8")
        env = _stripped_env({}, run_dir)
        warnings: list[str] = []
        status = "ok"
        stdout = ""
        stderr = ""
        rc = None
        try:
            proc = subprocess.run(
                [str(py_exe), "-B", "-u", "-X", "utf8", "analysis.py"],
                cwd=str(run_dir),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            rc = proc.returncode
            stdout = proc.stdout or ""
            stderr = proc.stderr or ""
            if rc != 0:
                status = "error"
                warnings.append(f"Python 返回退出码 {rc}")
        except subprocess.TimeoutExpired as exc:
            status = "timeout"
            stdout = (exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
            stderr = (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
            warnings.append(f"Python 执行超过 {timeout} 秒已终止。")
        except Exception as exc:
            status = "error"
            warnings.append(_redact(str(exc))[:300])

        data_out: dict[str, Any] = {"exit_code": rc, "files_created": []}
        res_json = run_dir / "result.json"
        if res_json.is_file() and res_json.stat().st_size <= _MAX_RESULT_BYTES:
            try:
                data_out["result_json"] = json.loads(res_json.read_text(encoding="utf-8", errors="replace"))
            except ValueError:
                warnings.append("result.json 不是合法 JSON。")
        out_csvs = []
        for p in sorted(run_dir.glob("*.csv")):
            if p.name in self.csv_files:
                continue
            if p.stat().st_size <= _MAX_RESULT_BYTES:
                data_out["files_created"].append(p.name)
                out_csvs.append(_parse_csv_preview(p))
        if out_csvs:
            data_out["csv_outputs"] = out_csvs

        combined = stdout + ("\n[stderr]\n" + stderr if stderr.strip() else "")
        hash_issues = self._verify_data_hashes(run_dir)
        if hash_issues:
            status = "error"
            warnings.extend(hash_issues)
        return self._record_receipt(
            tool="run_python_analysis",
            purpose=purpose,
            status=status,
            code=code,
            data=data_out,
            stdout=combined,
            warnings=warnings,
            elapsed_ms=int((time.monotonic() - t0) * 1000),
            extra={"input_hashes_verified": not hash_issues},
        )

    def execute_tool(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        args = args or {}
        if name == "describe_panel":
            return self.describe_panel(args.get("purpose") or "描述面板结构")
        if name == "mechanism_diagnostics":
            return self.mechanism_diagnostics(args.get("purpose") or "确定性机制诊断")
        if name == "stata_ols_cluster":
            rf = args.get("round_filter")
            return self.stata_ols_cluster(
                str(args.get("outcome", "")),
                str(args.get("predictor", "")),
                str(args.get("cluster", "community_id")),
                int(rf) if rf is not None and str(rf).strip() != "" else None,
                args.get("purpose") or "Stata 聚类 OLS",
            )
        if name == "run_stata_do":
            return self.run_stata_do(
                str(args.get("code", "")),
                args.get("purpose") or "自定义 Stata 分析",
            )
        if name == "run_python_analysis":
            return self.run_python_analysis(
                str(args.get("code", "")),
                args.get("purpose") or "自定义 Python 分析",
            )
        return self._record_receipt(
            tool=str(name),
            purpose=str(args.get("purpose", "")),
            status="error",
            warnings=[f"未知工具: {name}"],
        )

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.poll() is None:
                    self._proc.terminate()
                    try:
                        self._proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self._proc.kill()
                        self._proc.wait(timeout=3)
            finally:
                self._proc = None
