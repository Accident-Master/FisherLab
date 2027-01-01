"""Check the public replay and draw its GitHub figure. Never calls a model.

With --database, compare against an authorized local copy of the original run.
No records from the database are written to disk.
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def activity(frame, ids, previous):
    """Only public node numbers, message participation and service transitions."""
    events = {"applied": [], "completed": [], "blocked": []}
    for person, number in ids.items():
        state = frame["states"][person]["service_state"]
        if previous.get(person, "none") != state:
            events[state].append(number)
        previous[person] = state
    events["speaking"] = sorted({ids[m["sender_id"]] for m in frame["pending_messages"]
                                if m.get("target_id") != "institution"})
    return events


def check_database(path, experiment, sample):
    sys.path[:0] = [str(ROOT/"studio"), str(ROOT/"engine")]
    from education.fisherlab.queries import reconstruct_frame
    from lab31.review import study
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if not experiment:
            rows = db.execute("select distinct experiment_id from fl_worlds").fetchall()
            if len(rows) != 1:
                raise ValueError("Select a single run with --experiment")
            experiment = rows[0][0]
        def frame(r):
            return reconstruct_frame(db, experiment, "main", r)
        base = frame(0)
        ids = {p:i for i,p in enumerate(sorted(base["states"]))}
        assert len(ids) == sample["n"] and base["seed"] == sample["seed"]
        first, previous = [], {}
        assert len(sample["activity"]) == sample["rounds"]
        for r in range(1, sample["rounds"]+1):
            fr = frame(r)
            assert activity(fr, ids, previous) == sample["activity"][r-1]
            assert fr["metrics"]["model_n"] == 40
            assert fr["metrics"]["completed_n"] == sample["completed"][r-1]
            for person, info in sorted(fr["social"]["log"]["exposure"].items()):
                parent = ids.get(info["sender"], -1)
                assert (parent == -1) == (info["source"] == "direct")
                first.append([ids[person], r, parent])
            if r in (4,5):
                pid = "R0293" if r == 4 else "R0958"
                msg, = [m for m in fr["pending_messages"] if m["sender_id"] == pid]
                assert msg["target_id"] == ("" if r == 4 else "R0293")
                assert msg["text"] in (DOCS/"index.html").read_text("utf8")
        assert first == sample["first"]
        report = study(db, experiment, "main", sample["rounds"])
        assert [row["speakers"] for row in report["diffusion"]] == sample["speakers"]
        applied = db.execute("""select round,count(*) from fl_jobs where experiment_id=?
            and branch_id='main' and status='APPLIED' and task_kind='decision'
            and origin='deepseek' and actual_model='deepseek-flash' group by round""",(experiment,))
        assert dict(applied.fetchall()) == {i:40 for i in range(1,13)}
        print("Verified original simulation, decisions, messages and timeline.")


def figure(sample):
    xs = [78+i*66 for i in range(12)]
    y = lambda value: 320-value*.232
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1040 388" font-family="Segoe UI,Microsoft YaHei,sans-serif" font-size="17" fill="#456863">',
           '<title>公交月票模拟的累计获知、讨论与完成行动人数</title>',
           '<rect width="1040" height="388" rx="20" fill="#f0f7f4"/>',
           '<text x="40" y="46" fill="#093c39" font-weight="600" font-size="22">公交月票实验 · 逐轮累计人数</text>',
           '<text x="994" y="46" text-anchor="end">DeepSeek Flash  /  1,000 人  /  均衡混合</text>']
    for count in range(0,1001,250):
        h = y(count)
        svg.append(f'<text x="62" y="{h+6}" text-anchor="end">{count}</text><path stroke="#c9dfd9" d="M78 {h}H814"/>')
    for i,x in enumerate(xs,1):
        svg.append(f'<text x="{x}" y="354" text-anchor="middle">{i}</text>')
    svg.append('<path d="M210 112V320" stroke="#78978c" stroke-dasharray="4 4"/><text x="210" y="98" text-anchor="middle">官方发布</text><text x="831" y="354">轮次</text>')
    known = [sum(t<=i for _,t,_ in sample["first"]) for i in range(1,13)]
    for k,(name,color,series) in enumerate([("获知","#037d6b",known),("讨论","#455894",sample["speakers"]),("行动","#a65210",sample["completed"])]):
        points = " ".join(f"{x},{y(v)}" for x,v in zip(xs,series))
        svg.append(f'<polyline points="{points}" stroke="{color}" fill="none" stroke-width="3.6" stroke-linejoin="round"/>')
        for x,v in zip(xs,series):
            svg.append(f'<circle cx="{x}" cy="{y(v)}" r="4.2" fill="{color}" stroke="white"/>')
        pos=86+32*k
        svg.append(f'<path d="M810 {y(series[-1])}L843 {pos}" stroke="{color}"/><text x="852" y="{pos+6}" fill="{color}" font-weight="600" font-size="20">{name}   {series[-1]} 人</text>')
    return "\n".join(svg+["</svg>", ""])


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database",type=Path)
    parser.add_argument("--experiment")
    parser.add_argument("--draw",action="store_true")
    args=parser.parse_args()
    sample=json.loads((DOCS/"sample.js").read_text("utf8").split("const sample = ",1)[1].strip().rstrip(";"))
    if args.database:
        check_database(args.database, args.experiment, sample)
    path=DOCS/"assets"/"timeline.svg"
    if args.draw:
        path.write_bytes(figure(sample).encode())
    assert figure(sample) == path.read_text("utf8")
    print("Verified timeline.svg")
