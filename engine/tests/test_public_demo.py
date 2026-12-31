"""Public release smoke test: exercise the same offline example used by the site."""
from pathlib import Path
import subprocess
import json
import sys

def test_website_replays_from_clean_database():
    root = Path(__file__).resolve().parents[2]
    raw = subprocess.check_output([sys.executable, "-B", str(root/"tools"/"demo.py")], cwd=root)
    sample = json.loads(raw)
    saved = (root / "docs" / "sample.js").read_text("utf8").split("const sample = ", 1)[1]
    assert json.loads(saved.strip().rstrip(";")) == sample
    timeline = {i: t for i,t,_ in sample["first"]}
    assert len(timeline) == len(sample["first"])
    assert all(src == -1 or timeline[src] < t for _,t,src in sample["first"])

