"""Keep the offline reference reproducible and check the public hybrid replay separately."""
from pathlib import Path
import subprocess
import json
import sys

def test_offline_replays_from_clean_database():
    root = Path(__file__).resolve().parents[2]
    raw = subprocess.check_output([sys.executable, "-B", str(root/"tools"/"demo.py")], cwd=root)
    sample = json.loads(raw)
    saved = (root / "tools" / "offline-sample.js").read_text("utf8").split("const sample = ", 1)[1]
    assert json.loads(saved.strip().rstrip(";")) == sample
    timeline = {i: t for i,t,_ in sample["first"]}
    assert len(timeline) == len(sample["first"])
    assert all(src == -1 or timeline[src] < t for _,t,src in sample["first"])


def test_public_hybrid_timeline():
    root = Path(__file__).resolve().parents[2]
    saved = (root / "docs" / "sample.js").read_text("utf8").split("const sample = ", 1)[1]
    sample = json.loads(saved.strip().rstrip(";"))
    assert (sample["n"], sample["rounds"], sample["at"]) == (1000, 12, 3)
    timeline = {i: t for i, t, _ in sample["first"]}
    assert len(timeline) == len(sample["first"]) == 999
    assert all(0 <= i < 1000 and 3 <= t <= 12 for i,t in timeline.items())
    assert all((src == -1 and t == 3) or (t > 3 and timeline[src] < t)
               for _,t,src in sample["first"])
    assert [sum(t <= r for t in timeline.values()) for r in range(1,13)] == [
        0,0,200,652,897,967,991,997,999,999,999,999]
    assert sample["speakers"] == [0,0,96,362,591,697,779,823,855,874,892,901]
    assert sample["completed"] == [0,0,0,75,175,275,375,475,575,675,775,794]
    states, speakers = {}, set()
    assert len(sample["activity"]) == 12
    for r, events in enumerate(sample["activity"], 1):
        assert set(events) == {"applied","completed","blocked","speaking"}
        changed = set()
        for state in ("applied","completed","blocked"):
            for pid in events[state]:
                assert timeline[pid] <= r and pid not in changed
                if state == "applied":
                    assert states.get(pid) in (None, "blocked")
                else:
                    assert states.get(pid) == "applied"
                states[pid] = state
                changed.add(pid)
        assert len(events["speaking"]) == len(set(events["speaking"]))
        assert all(timeline[pid] <= r for pid in events["speaking"])
        speakers.update(events["speaking"])
        assert len(speakers) == sample["speakers"][r-1]
        assert list(states.values()).count("completed") == sample["completed"][r-1]
    assert list(states.values()).count("blocked") == 132
    assert list(states.values()).count("applied") == 14


def test_deepseek_reference_limit(monkeypatch):
    import pytest
    root = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(root/"studio"))
    from education.fisherlab import decision_wire as wire
    from education.fisherlab.commands import FisherLabError

    task = dict(run="demo", person_id="R0001", round=4, aware=False,
                contacts=["R0002"], environment=dict(id="env", topic="day"),
                daily=[dict(sender="R0002", id=str(x), text="你好") for x in range(4)])
    prompt = wire.messages(task)[0]["content"]
    assert prompt.startswith(wire.FORMAT) and "最多引用3个" in prompt
    message = dict(move="D.reply", to="R0002", via=[1,2,3], text="你好",
                   signal=0, private=5000, reason="打招呼")
    assert wire.decode(task, message, {})["evidence"] == ["0","1","2"]
    with pytest.raises(FisherLabError, match="不超过3项"):
        wire.decode(task, dict(message, via=[1,2,3,4]), {})

