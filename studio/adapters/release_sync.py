"""One-command release inspection, staging, contract verification, and activation.

Usage:
    python -m adapters.release_sync check
    python -m adapters.release_sync sync
    python -m adapters.release_sync sync --engine-dir <path>
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .engine_backend import (
    ACTIVE_MANIFEST_PATH,
    INTEGRATION_ROOT,
    get_engine_dir,
    inspect_ready_manifest,
    load_active_manifest,
    run_contract_smoke_subprocess,
    stage_release,
)


def sync_latest_release(
    engine_dir: Path | None = None,
    integration_root: Path | None = None,
) -> dict[str, Any]:
    """Check READY.json, copy to integration dir, verify in clean subprocess, activate atomically."""
    eng_dir = (engine_dir or get_engine_dir()).resolve()
    root = (integration_root or INTEGRATION_ROOT).resolve()
    manifest_path = root / "active_build.json"
    info = inspect_ready_manifest(eng_dir)
    previous = load_active_manifest(root)
    if not info["ready"]:
        return {
            "activated": False,
            "reason": info["reason"],
            "engine_dir": str(eng_dir),
            "previous_active": previous,
        }

    manifest = info["manifest"]
    build_id = str(manifest["build_id"])
    release_dir = Path(info["release_dir"])
    staged_dir = stage_release(release_dir, build_id, root)
    ok, smoke = run_contract_smoke_subprocess(staged_dir, python_exe=sys.executable)
    if not ok:
        return {
            "activated": False,
            "reason": f"发布物 {build_id} 未通过 WFL/1.0 契约冒烟检查，已保留上一个可用版本。",
            "build_id": build_id,
            "smoke": smoke,
            "previous_active": previous,
        }

    active = {
        "protocol": manifest["protocol"],
        "build_id": build_id,
        "engine_version": smoke.get("engine_version"),
        "capabilities": smoke.get("capabilities", []),
        "staged_dir": str(staged_dir),
        "source_release_dir": str(release_dir),
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "smoke_checks": smoke.get("checks", []),
    }
    root.mkdir(parents=True, exist_ok=True)
    tmp_path = manifest_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(active, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(manifest_path)
    return {
        "activated": True,
        "reason": f"已验证并切换至真实引擎 {build_id}（{active['engine_version']}）。",
        "active": active,
    }


def find_free_port(start: int = 8502, max_tries: int = 50) -> int:
    """Locate a free local TCP port starting at `start`."""
    for port in range(int(start), int(start) + int(max_tries)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No free port found in range {start}..{start + max_tries - 1}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WeiboFish Lab WFL/1.0 release sync utility")
    parser.add_argument("action", choices=("check", "sync", "status", "port"), default="check", nargs="?")
    parser.add_argument("--engine-dir", type=Path, default=None)
    parser.add_argument("--start-port", type=int, default=8502)
    args = parser.parse_args(argv)

    if args.action == "port":
        print(find_free_port(args.start_port))
        return 0
    if args.action == "check":
        res = inspect_ready_manifest(args.engine_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ready"] else 2
    if args.action == "status":
        print(json.dumps(load_active_manifest(INTEGRATION_ROOT) or {"active": None}, ensure_ascii=False, indent=2))
        return 0
    res = sync_latest_release(args.engine_dir)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["activated"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
