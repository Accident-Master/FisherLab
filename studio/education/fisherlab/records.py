"""Local CSS measurement layer. No respondent/external identifiers, no network."""

import random, re, xml.etree.ElementTree as ET, zipfile, hashlib, json, math, threading, html
from pathlib import Path
from functools import lru_cache
from .commands import FisherLabError

import os
SOURCE = Path(os.environ.get("FISHERLAB_CSS2023", Path.home() / ".fisherlab" / "CSS2023" / "excel_CSS2023.xlsx"))
DIGEST = "8380e2fae54732dbef9789c755b5ab5ca7a8fad0cc5f41985a3dc43b6fa796f5"
VERSION = "css2023-record-v1"
FIELDS = "a1c1 a1b1 a1d1 a1e1 cx a4a b1 OCCPT1 b11a1 PincomR PincomR5 d3b7_1 d3b_7 d3a6 g3a_15 g3a_1 g3a_2 e5_6 f1a_3 weight".split()
A = "d3b7_1 e5_6 g3a_1 g3a_2 g3a_15".split()
B = ["d3b_7", "d3b_1", "d3b_2"]
mutex = threading.Lock()


def rows(z):
    buf = b""
    with z.open("xl/worksheets/sheet1.xml") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            parts = (buf + chunk).split(b"</row>")
            buf = parts.pop()
            for part in parts:
                yield part[part.index(b"<row ") :] + b"</row>"


def col(i):
    s = ""
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s.encode()


def check(ok):
    if not ok:
        raise FisherLabError(
            "INVALID_INPUT",
            "本机 CSS2023 文件或字典版本不匹配，请检查原文件或明确选择合成人口。",
        )


@lru_cache(maxsize=1)
def load(stamp):
    check(hashlib.sha256(SOURCE.read_bytes()).hexdigest() == DIGEST)
    with zipfile.ZipFile(SOURCE) as z:
        labels = {}
        for row in ET.fromstring(z.read("xl/worksheets/sheet2.xml")).find(
            "{*}sheetData"
        ):
            x = ["".join(c.itertext()).strip() for c in row]
            if x[0] in FIELDS + B:
                check(x[2] == "数字")
                labels[x[0]] = json.loads(x[5]) if len(x) > 5 and x[5] else {}
        reverse = {k: {v: int(i) for i, v in m.items()} for k, m in labels.items()}
        it = rows(z)
        names = ["".join(c.itertext()).strip() for c in ET.fromstring(next(it))]
        codes = [
            m[1] if m else None for m in (re.search(r"\[([^\]]+)\]$", s) for s in names)
        ]
        check(
            len(codes) == 997
            and all(codes.count(k) == 1 and k in labels for k in FIELDS + B)
        )
        take = {col(codes.index(k) + 1): k for k in sorted(set(FIELDS + B))}
        rx = re.compile(
            rb'<c r="(' + b"|".join(take) + rb')\d+"[^>]*><is><t[^>]*>([^<]*)</t>'
        )
        pool = []
        for index, row in enumerate(it, 2):
            d = {}
            for name, val in rx.findall(row):
                k = take[name]
                raw = html.unescape(val.decode()).strip()
                x = reverse[k].get(raw)
                if x is None:
                    try:
                        x = float(raw)
                    except ValueError:
                        continue
                    if not math.isfinite(x):
                        continue
                    if x.is_integer():
                        x = int(x)
                d[k] = x
            age = 2023 - d.get("a1c1", 0)
            if not 18 <= age <= 69 or d.get("weight", 0) <= 0:
                continue
            # Positive evidence from at least two independent items. No blank-cell routing.
            a = sum(d.get(k, 0) > 0 for k in A)
            b = sum(d.get(k, 0) > 0 for k in B)
            form = "A" if a >= 2 and not b else "B" if b >= 2 and not a else "unknown"
            values = {k: d.get(k) for k in FIELDS}
            view = {
                k: labels[k].get(str(x), str(x) if x is not None else "空白")
                for k, x in values.items()
            }
            for k in A + ["d3b_7"]:
                if (
                    form != "unknown"
                    and ((k in A) != (form == "A"))
                    and values[k] is None
                ):
                    view[k] = "未问"
            key = {"A": "d3b7_1", "B": "d3b_7"}.get(form)
            pool.append(
                dict(
                    local_row=index,
                    values=values,
                    labels=view,
                    form=form,
                    happiness=values.get(key),
                    age=age,
                    version=VERSION,
                    sha256=DIGEST,
                )
            )
        check(index == 13036)
    return pool


def sample(n, seed):
    with mutex:
        check(SOURCE.is_file())
        pool = load(SOURCE.stat().st_mtime_ns)
    if not 0 < n <= len(pool):
        raise FisherLabError("INVALID_INPUT", "人口超过可用记录，禁止复制。")
    rng = random.Random("records-v1:" + str(seed))
    return sorted(
        pool, key=lambda x: -math.log1p(-rng.random()) / x["values"]["weight"]
    )[:n]


def projection(row):
    v = row["labels"]
    a = row["age"]
    return dict(
        age_band="18–29"
        if a < 30
        else "30–44"
        if a < 45
        else "45–59"
        if a < 60
        else "60–69",
        gender=v["a1b1"],
        education=v["a1d1"],
        marital=v["a1e1"],
        urban=v["cx"],
        hukou=v["a4a"],
        employment=v["b1"],
        occupation=v["OCCPT1"],
        income_band=v["PincomR5"],
    )


def view(c, exp, p):
    row = c.execute(
        "select record from person_static where experiment_id=? and person_id=?",
        (exp, p["id"]),
    ).fetchone()
    fields = {
        k: p[k]
        for k in (
            "age_band",
            "gender",
            "education",
            "marital",
            "urban",
            "hukou",
            "occupation",
            "income_band",
            "employment",
        )
        if k in p
    }
    data = dict(
        role_summary=p["role_summary"],
        background=fields,
        scenario={
            k: p[k]
            for k in (
                "need",
                "time_access",
                "cost_sensitivity",
                "digital_access",
                "verify_tendency",
            )
            if k in p
        },
    )
    if row:
        d = json.loads(row[0])
        data.update(
            css=dict(
                form=d["form"],
                age=d["age"],
                version=d["version"],
                labels=d["labels"],
                values=d["values"],
            )
        )
    return data
