"""Read-only FisherLab research-1 adapter. No model-generated code is executed."""

from __future__ import annotations
from collections import Counter, defaultdict
from pathlib import Path
import csv, hashlib, io, json, math, os, re, subprocess, tempfile, zipfile
from .argoism_bridge import _stripped_env, _sha256_file

SEED = 3321807
OUTCOMES = (
    "y",
    "attitude_bp",
    "trust_bp",
    "y_happiness",
    "y_public",
    "y_private",
    "y_participation",
    "y_voice",
    "y_reach",
    "y_satisfaction",
    "y_custom",
)
TRAITS = ("digital_access", "peer_sensitivity", "cost_sensitivity", "verify_tendency")
NAMES = [
    "desc_stats",
    "did_baseline",
    "event_study",
    "robustness",
    "placebo_test",
    "endogeneity",
    "mechanism_tests",
    "heterogeneity",
    "moderation",
]
TITLES = [
    "描述统计与基线均衡",
    "基准估计",
    "事件研究与事前检验",
    "敏感性分析",
    "置换分布",
    "识别与外溢",
    "响应渠道",
    "基线异质性",
    "连续调节",
]


def readcsv(p):
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def num(x):
    try:
        v = float(x)
        if math.isfinite(v) and abs(v) < 1e30:
            return v
    except (TypeError, ValueError):
        pass
    return None


def dump(p, obj):
    p.write_text(
        json.dumps(obj, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf8"
    )


def _exposure_history(src, raw, at):
    """One event, receipt, timing and state check for every statistical track."""
    paths = defaultdict(dict)
    first = {}
    bad = set()
    social = Counter()
    direct = Counter()
    event = {
        (x["event_id"], x["sender"], x["kind"]): int(x["round"])
        for x in readcsv(src / "events.csv")
        if x["evidence"] == "event"
    }
    from . import support34

    modern = (src / "world_plan.json").exists()
    if modern:
        card = json.loads((src / "world_plan.json").read_text(encoding="utf8"))[
            "policy_digest"
        ]
    proof = {}
    upstream = 0
    for x in readcsv(src / "receipts.csv"):
        i = x["recipient"]
        t = int(x["round"])
        if x["channel"] == "service":
            continue
        if (
            event.get((x["event_id"], x["sender"], x["kind"]), t + 1) > t
            or x["logical_at"] != f"{t}.2"
            or t < at
            or x["channel"] not in ("institution", "social")
        ):
            bad.add(i)
            continue
        (social if x["channel"] == "social" else direct)[i, t] += 1
        if modern:
            proof[i, t, x["receipt_id"]] = x
        upstream += bool(x["upstream_receipt_id"])
        first[i] = min(t, first.get(i, t))
    if modern:
        by_receipt = {k[2]: m for k, m in proof.items()}
        for (recipient, t, rid), m in proof.items():
            if m["sender"] == "institution":
                continue
            parent = by_receipt.get(m["upstream_receipt_id"])
            if (
                not parent
                or parent["recipient"] != m["sender"]
                or int(parent["round"]) >= t
            ):
                bad.add(recipient)
    T = max(int(x["round"]) for x in raw)
    for x in raw:
        i = x["person_id"]
        t = int(x["round"])
        if t in paths[i]:
            raise ValueError("面板主键重复")
        paths[i][t] = x
        g = first.get(i, 0)
        aware = bool(g and t >= g)
        if modern and t == g and g:
            rc = proof.get((i, t, x.get("first_receipt")))
            if (
                not rc
                or x.get("first_parent", "") != rc["upstream_receipt_id"]
                or x.get("policy_card") != card
                or support34.effective(
                    g, num(x.get("read_phase")), num(x.get("measure_phase"))
                )
                != g
                or num(x.get("read_phase")) != 2
                or x.get("first_source")
                != ("direct" if rc["sender"] == "institution" else "indirect")
                or (rc["sender"] != "institution" and not rc["upstream_receipt_id"])
            ):
                bad.add(i)
        if x["aware"] != str(int(aware)) or x["aware_at"] != (str(g) if aware else ""):
            bad.add(i)
    return paths, first, bad, social, direct, upstream, T


def _auxiliary_history(src, raw, plan):
    at = int(plan["at"])
    paths, first, bad, _, _, _, head = _exposure_history(src, raw, at)
    if plan["design"] not in ("observe", "random") or not 0 < at <= head:
        raise ValueError("无有效分析设计、事前期或事后期。")
    if plan["design"] == "random":
        treated = set(plan.get("treated", []))
        if (plan.get("version") != "research-1" or not treated <= set(paths)
                or any(plan.get(k) for k in ("strata", "clusters", "blocks"))
                or plan.get("unit", "person") != "person"
                or any(x.get("treated") != str(int(i in treated)) or x.get("post") != str(int(t >= at))
                       for i, path in paths.items() for t, x in path.items())):
            raise ValueError("原始随机单位、分派或干预时间不可核验，已停止扩展推断。")
    for path in paths.values():
        for row in path.values():
            if row.get("present") != "1":
                for key in ("y","attitude_bp","trust_bp","happiness_bp","satisfaction_bp",
                            "y_happiness","y_impact","y_participation","y_voice","y_reach","y_public","y_satisfaction"):
                    row[key] = None
    return paths, first, bad, head


def prepare(src, work, dep, weight=50):
    if (
        dep not in (*OUTCOMES, "blend", "y_impact")
        or type(weight) != int
        or not 0 <= weight <= 100
    ):
        raise ValueError("未知因变量")
    meta = json.loads((src / "research.json").read_text(encoding="utf8"))
    plan = meta["plan"]
    rand = plan["design"] == "random"
    at = int(plan["at"])
    if plan["design"] not in ("observe", "random"):
        raise ValueError("未支持的分配契约")
    raw = readcsv(src / "person_round.csv")
    static = {p["person_id"]: p for p in readcsv(src / "person_static.csv")}
    if dep == "y_impact" and not raw[0].get("y_impact"):
        raise ValueError("旧版面板没有动态影响分")
    if dep == "blend":
        for x in raw:
            a, b = num(x.get("attitude_bp")), num(x.get("trust_bp"))
            x["blend"] = (
                None
                if a is None or b is None
                else (weight * a + (100 - weight) * b) / 100
            )
    from . import support34
    paths, first, bad, social, direct, upstream, T = _exposure_history(src, raw, at)
    treated = set(plan.get("treated", []))
    warnings = []
    errors = []
    if dep != "y":
        warnings.append("本次为事后选定的探索性指标，原冻结指标未变。")
    if dep == "blend":
        warnings.append(
            f"全员全期自定义结果 = 态度 × {weight}% + 信任 × {100 - weight}%。"
        )
    if rand and (
        plan.get("version") != "research-1"
        or not treated <= set(paths)
        or any(plan.get(k) for k in ("strata", "clusters", "blocks"))
        or plan.get("unit", "person") != "person"
    ):
        errors.append("无法复核原始随机单位或分层契约，已停止推断和置换。")
    for i, a in paths.items():
        if rand and any(
            x["treated"] != str(int(i in treated)) or x["post"] != str(int(t >= at))
            for t, x in a.items()
        ):
            errors.append("原始分派或干预时点与导出面板冲突。")
            break
    primary = plan["primary"] if dep == "y" else dep.removeprefix("y_")
    if not rand and primary == "reach":
        errors.append(
            "获知指标与处理定义重合，不能用首次获知解释获知本身。可另选信任或态度并标注探索性。"
        )
    if not 0 < at <= T:
        errors.append("没有有效事前期或事后期。")
    if at <= 1:
        warnings.append("计划投放前只有基线或无基线，不能联合检验投放前趋势。")
    if not rand:
        warnings.append(
            "网络位置、选择性关注与传播外溢可能共同决定获知时间。仅解释为模拟中的暴露相关变化。"
        )
    warnings.append(
        "事前检验不显著不能证明平行趋势。小聚类、网络依赖与多重比较会影响精度。"
    )
    valid = set()
    for i, a in paths.items():
        if set(a) != set(range(T + 1)) or any(
            x["present"] != "1" or num(x.get(dep)) is None for x in a.values()
        ):
            continue
        if rand or i not in bad:
            valid.add(i)
    missing = len(paths) - len(valid - (bad if not rand else set()))
    if missing:
        warnings.append(
            f"{missing} 人轨迹缺失或获知不可核验，完整轨迹样本可能存在选择偏差。"
        )
    if rand and missing and valid:
        errors.append("随机样本存在缺测，无法保证完整分派 ITT，未对子样本重随机化。")
    if not valid:
        errors.append("缺少完整的事前及事后因变量记录，未填零或替换因变量。")
    counts = Counter(first.get(i, 0) for i in valid)
    end = T
    if rand:
        if valid and min(len(valid & treated), len(valid - treated)) < 5:
            errors.append("原分派组或对照组不足 5 人。")
    else:
        small = {g for g, n in counts.items() if g and n < 5}
        if small:
            warnings.append("剔除小于 5 人的获知队列，详见样本清单。")
            valid = {i for i in valid if first.get(i, 0) not in small}
        while end > 0 and sum(i not in first or first[i] > end for i in valid) < 5:
            end -= 1
        if end < T:
            warnings.append(f"较晚轮次缺少至少 5 位可比对照，共同支持窗口截止 R{end}。")
        if not any(0 < first.get(i, 0) <= end for i in valid):
            errors.append("无可识别的获知队列、事前期或尚未获知对照。")
    if (
        valid
        and len({num(x[dep]) for i in valid for t, x in paths[i].items() if t <= end})
        < 2
    ):
        errors.append("分析窗口内因变量无有效变异。")
    comm = {k: j + 1 for j, k in enumerate(sorted({x["community_id"] for x in raw}))}
    contam = len((set(paths) - treated) & set(first) - bad) if rand else None
    if rand:
        warnings.append(
            f"原对照中 {contam} 人已获知，{len((set(paths) - treated) & bad)} 人状态未知。保留原分派，传播干扰可能改变 ITT。"
        )
    if bad:
        warnings.append(f"{len(bad)} 人的收件与状态记录无法互证，未归入从未获知。")
    info = dict(
        design=plan["design"],
        primary=plan["primary"],
        blend_weight=weight if dep == "blend" else None,
        dep=dep,
        metric=primary,
        at=at,
        end=end,
        head=T,
        n=len(paths),
        used=len(valid),
        unknown=len(bad),
        never=len(set(paths) - set(first) - bad),
        contaminated=contam,
        cohorts=dict(sorted(counts.items())),
        warnings=warnings,
        errors=list(dict.fromkeys(errors)),
        seed=SEED,
        data_sha256=_sha256_file(src / "person_round.csv"),
        experiment=raw[0]["experiment_id"],
        branch=raw[0]["branch_id"],
        build=raw[0]["build"],
        contract=plan.get("digest"),
        social=sum(social.values()),
        institution=sum(direct.values()),
        forwarded=upstream,
        timing="当前实验政策信息流 · 非服务收件阶段 2 → 决策 → 轮末状态。首次收件须与 aware_at 及状态轨迹一致。",
    )
    support34.attach(info, paths, first, bad, dep, num, src, work)
    keys = [
        "id",
        "t",
        "comm",
        "keepid",
        "group0",
        "post",
        "g",
        "seen",
        "peer",
        "inst",
        "out",
        "received",
        "expressed",
        "completed",
        "queued",
        *OUTCOMES,
        *TRAITS,
    ]
    with (work / "econ.csv").open("w", newline="", encoding="utf8") as file:
        writer = csv.writer(file)
        writer.writerow(keys)
        for j, i in enumerate(sorted(paths), 1):
            g = first.get(i, 0) if i not in bad else None
            for t, x in sorted(paths[i].items()):
                writer.writerow(
                    [
                        j,
                        t,
                        comm[x["community_id"]],
                        int(i in valid and t <= end),
                        int(i in treated),
                        int(t >= at),
                        g,
                        None if g is None else int(bool(g and t >= g)),
                        social[i, t],
                        direct[i, t],
                        num(x[dep]),
                        *[num(x.get(k)) for k in keys[11:] if k not in TRAITS],
                        *[num(static.get(i, {}).get(k)) for k in TRAITS],
                    ]
                )
    return info


def run(src, work, exe, dep="y", weight=50):
    info = prepare(src, work, dep, weight)
    dump(work / "design.json", info)
    code = Path(__file__).with_name("analysis.do").read_text(encoding="utf-8-sig")
    for k, v in dict(
        OK=int(not info["errors"]),
        END=info["end"],
        AT=info["at"],
        RANDOM=int(info["design"] == "random"),
    ).items():
        code = code.replace("@" + k + "@", str(v))
    (work / "analysis.do").write_text(code, encoding="utf8")
    # The installed binary was built on Stata 19.5. Load only the known local
    # source in this process. Never execute its mlib publishing commands.
    boot = Path.home() / "ado/plus/b/boottest.mata"
    if (
        boot.is_file()
        and _sha256_file(boot)
        == "8438cfbb6784b919ce354b360ec7213d41413e45d5eb86ac6e5785991b2435af"
    ):
        (work / "boot_local.do").write_text(
            boot.read_text(encoding="utf8").split("mata mlib create")[0] + "end\n",
            encoding="utf8",
        )
    if not exe:
        raise ValueError("未找到 Stata 18 MP")
    subprocess.run(
        [str(exe), "/e", "do", "analysis.do"],
        cwd=work,
        env=_stripped_env({"USERPROFILE": str(Path.home())}, work),
        timeout=240,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    log = work / "analysis.log"
    if log.exists():
        txt = log.read_text(encoding="utf8", errors="replace")
        log.write_text(
            "Stata 18 MP\n"
            + txt.partition(". do analysis.do")[2]
            .replace(str(Path.home()), "%USERPROFILE%")
            .replace("\r", ""),
            encoding="utf8",
        )
    if not (work / "complete.txt").exists():
        raise ValueError("Stata 未正常完成，请查阅脱敏日志")
    return info


def collect(work, info):
    def rows(name):
        path = work / (name + ".csv")
        words = {
            "variable",
            "section",
            "model",
            "outcome",
            "term",
            "fe",
            "cluster",
            "test",
        }
        return (
            [
                {k: v if k in words else num(v) for k, v in r.items()}
                for r in readcsv(path)
            ]
            if path.exists()
            else []
        )

    fits = rows("results")
    stats = rows("stats")
    tests = rows("tests")
    draws = rows("permutations")
    rand = info["design"] == "random"
    main = next(
        (
            x
            for x in fits
            if x["model"] == ("ITT" if rand else "CS")
            and x["section"] == "baseline"
            and not x["rc"]
        ),
        None,
    )
    if not main and not info["errors"]:
        info["errors"].append("主模型不可估计，请查看 Stata 返回码。")
    for x in fits:
        if x["se"] is None or x["se"] <= 1e-12:
            for col in ("se", "lo", "hi", "p"):
                x[col] = None
    for x in tests:
        if x["test"] == "pre_F" and x["df"] != info["at"] - 1:
            x.update(stat=None, p=None, rc=498)
    if (
        main
        and rand
        and info["at"] > 1
        and not any(x["test"] == "pre_F" and x["p"] != None for x in tests)
    ):
        info["warnings"].append("事前系数协方差秩不足或检验失败，联合检验不可用。")
    if (
        main
        and not rand
        and not any(x["test"] == "cohort_pre" and x["p"] != None for x in tests)
    ):
        info["warnings"].append("队列事前联合检验不可用，可能缺少可检验的事前变化。")
    success = (
        main
        and len(draws) == 500
        and all(
            x["attempt"] == j
            and x["failed"] == 0
            and x["estimate"] is not None
            and x["observed"] is not None
            and abs(main["coef"] - x["observed"]) < 1e-8
            for j, x in enumerate(draws, 1)
        )
    )
    if not success and not info["errors"]:
        info["errors"].append("置换失败或统计量与主估计不一致，未给出经验 p。")
    perm = dict(
        seed=SEED,
        attempts=len(draws),
        failed=sum(bool(x["failed"]) for x in draws),
        expected=500,
        p=draws[0]["empirical_p"] if success else None,
        observed=main["coef"] if success else None,
        values=[x["estimate"] for x in draws] if success else [],
        rule="居民级完全随机分配，固定原处理总数，居民轨迹整段保留"
        if rand
        else "整体交换获知队列标签，保留队列大小及每人轨迹，仅作伪队列诊断",
    )
    if success:
        extreme = sum(
            abs(x["estimate"])
            >= abs(perm["observed"]) - 1e-10 * max(1, abs(perm["observed"]))
            for x in draws
        )
        if perm["p"] is None or abs((extreme + 1) / 501 - perm["p"]) > 1e-10:
            raise ValueError("置换回执双侧计数不一致")
        perm["extreme"] = extreme
    if rand and main:
        info["warnings"].append(
            "野生自助法请求 999 次，少量社区时按 Rademacher 符号组合穷举。其离散尾频为零也不证明显著，详见日志。"
        )
    info["main"] = main
    return stats, fits, tests, perm


def battery(sess, root, dep, weight=50):
    if sess._verify_data_hashes():
        raise ValueError("输入快照哈希不一致")
    dst = root / "packages"
    dst.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=sess.runs_dir) as td:
        work = Path(td)
        try:
            info = run(sess.data_dir, work, sess.env_info.get("stata_exe"), dep, weight)
            stats, fits, tests, perm = collect(work, info)
        except (subprocess.TimeoutExpired, OSError, ValueError) as ex:
            info = (
                json.loads((work / "design.json").read_text(encoding="utf8"))
                if (work / "design.json").is_file()
                else dict(design="unknown", errors=[], warnings=[], dep=dep)
            )
            info["errors"].append(
                str(ex)[:120]
                if isinstance(ex, ValueError)
                else "Stata 超时或本地环境不可用，未采用部分估计。"
            )
            stats, fits, tests, perm = [], [], [], {}
        if sess._verify_data_hashes():
            raise ValueError("快照在分析期间发生变更")
        if info["errors"] and not fits:
            info["used"] = 0
        section = (
            "stats",
            "baseline",
            "event",
            "robust",
            "perm",
            "risk",
            "channel",
            "subgroup",
            "moderation",
        )
        code = (
            (work / "analysis.do").read_text(encoding="utf8")
            if (work / "analysis.do").is_file()
            else ""
        )
        for key, name, title in zip(section, NAMES, TITLES):
            rows = stats if key == "stats" else [x for x in fits if x["section"] == key]
            data = {"rows": rows, "engine": "Stata 18 MP", "section": key}
            if key == "baseline":
                data.update(profile=info)
            if key == "event":
                data.update(tests=tests)
            if key == "perm":
                data.update(perm)
            ok = any(not x.get("rc") for x in rows) or bool(data.get("values"))
            sess._record_receipt(
                tool=name,
                purpose=title,
                status="ok" if ok else "unavailable",
                code=code,
                data=data,
                warnings=[]
                if ok
                else info["errors"] or ["未满足样本、变异或识别条件，参见说明和日志。"],
            )
        dump(work / "diagnostics.json", info)
        dump(work / "results.json", sess.receipts[2:11])
        (work / "README.txt").write_text(
            """FisherLab · 本机模拟研究包。数据不代表真实世界政策效果。
在新目录解压后用 Stata 18 MP 进入此目录，执行 do analysis.do。会覆盖同名结果文件，复算前先复制。
source 是该截止轮的原始脱敏面板及字典。econ.csv 为数值化分析输入，id 按 person_id 字典序从一编号，comm 按社区编号。
t 为原轮次，out 为所选因变量，keepid 为共同支持窗口内的完整样本，group0 为原随机处理标记，g 为原首次获知轮次，零代表截止轮未获知，空为未知。
seen 是实际获知，peer、inst 是社交及机构收件数。观察轨道内部时间及已处理队列加一，较晚队列只在尚未处理期作对照。
全体描述及基线均衡见 stats。results 的 n 为观测行数，groups 为聚类数，ATTgt 对应两期配对，extra 是对照人数。
id+t 为个体与轮次固定效应，pairs 为组别时间差分。缺失标准误或零方差不作推断。rc 为命令或诊断返回码。
置换采用居民整段固定、随机交换原始标签，次数 500，种子 3321807。绝对值双侧含并列，数值容差 1e-10 × max(1,|真实值|)，加一修正。
若本机 boottest 二进制与 Stata 18 不兼容，用随附的本机源码加载器（原 GPL 源码去掉写入共享 mlib 的末尾命令）仅在进程内加载。
""",
            encoding="utf8",
        )
        files = {
            p.name: p
            for p in work.iterdir()
            if p.suffix in (".do", ".csv", ".json", ".log", ".txt")
            and p.name != "complete.txt"
        }
        files.update(
            {
                "source/" + k: sess.data_dir / k
                for k in (
                    "person_round.csv",
                    "person_static.csv",
                    "events.csv",
                    "receipts.csv",
                    "decisions.csv",
                    "dictionary.csv",
                    "research.json",
                    "argoism_import.json",
                    "interviews.md",
                    "interview_turns.csv",
                    "interview_threads.csv",
                    "world_plan.json",
                    "evidence34.json",
                    "initial_ties.json",
                    "social_rounds.json",
                    "case_pool.json",
                    "interventions.json",
                    "proofs.json",
                    "attempts.json",
                )
                if (sess.data_dir / k).exists()
            }
        )
        dump(work / "hashes.json", {k: _sha256_file(p) for k, p in files.items()})
        tmp = work / "replication.zip"
        with zipfile.ZipFile(tmp, "w", 8) as z:
            for k, p in files.items():
                z.write(p, k)
            z.write(work / "hashes.json", "hashes.json")
        digest = _sha256_file(tmp)
        os.replace(tmp, dst / (digest + ".zip"))
        return digest


def paper(receipts):
    info = receipts[3]["data"]["profile"]
    rand = info["design"] == "random"

    def text(s):
        return dict(type="p", text=s)

    def table(k):
        return dict(type="receipt_table", receipt_id=f"R{k}", caption=TITLES[k - 3])

    def chart(k):
        return dict(type="receipt_chart", receipt_id=f"R{k}")

    def sec(title, ids, *blocks):
        return dict(
            heading=title, citations=[f"R{i}" for i in ids], blocks=list(blocks)
        )

    strategy = (
        "沿用原随机分派 × 干预后，估计模拟样本的分派效应 ITT。无分层，单位为居民。未按事后获知改组。"
        if rand
        else "以居民首次实际获知为冲击。Callaway–Sant’Anna 组别时间差分，仅使用尚未及从未获知者。按各受支持的处理队列人数加权汇总处理后单元。"
    )
    boundary = (
        "展示分派对实际获知的第一阶段。传播可能绕过本人获知产生作用，排除限制和单调性未经确认，不报告工具变量因果估计。"
        if rand
        else "缺少外生工具变量。网络位置、选择性注意和相互影响会改变传播路径。不能把伪队列置换解释为随机分派检验。"
    )
    fit = (
        "主列 ITT 采用居民与轮次固定效应、居民聚类。另列社区聚类与受限野生聚类自助检验。混池及单向固定效应仅为规格比较。"
        if rand
        else "csdid 使用未处理对照与组内基期差分，无额外协变量，采用居民影响函数解析标准误及逐点区间。小队列和跨人依赖会降低精度。"
    )
    sections = [
        sec(
            "研究设计与识别边界",
            [1, 2, 4],
            text(strategy),
            text(info.get("timing", "")),
            dict(
                type="callout",
                tone="warn",
                text=" ".join(info["errors"] + info["warnings"]),
            ),
        ),
        sec(
            "描述统计与基线均衡",
            [3],
            text(
                "描述覆盖全部可用观测。随机分派另列基线均值、标准化差异与不等方差检验。"
            ),
            table(3),
        ),
        sec(
            "基准估计与动态响应",
            [4, 5],
            text(fit),
            text(
                "主模型不加入处理后变量。二元结果采用概率差。事件研究以前一期为参照，区间为逐点置信区间。"
            ),
            table(4),
            chart(5),
            table(5),
        ),
        sec(
            "敏感性与置换诊断",
            [6, 7],
            text(
                "替代指标只反映不同响应维度。随机分派在有足够事前期时补充提前一期的伪冲击，并用基线信任与时间趋势交互检验敏感性。"
            ),
            table(6),
            chart(7),
            table(7),
        ),
        sec("内生性与传播干扰", [8], text(boundary), table(8)),
        sec(
            "响应渠道",
            [9],
            text(
                "用相同处理定义分别考察收件、表达和服务状态。缺少基线时跳过。渠道指标不作为因果中介或控制变量。"
            ),
            table(9),
        ),
        sec(
            "基线异质性",
            [10],
            text(
                "按基线特质中位数分组。仅随机设计另列高低组差异交互项。不同子组显著性不能替代差异检验。"
            ),
            chart(10),
            table(10),
        ),
        sec(
            "连续调节",
            [11],
            text(
                "随机设计允许特质与轮次交互，DC 为分派与中心化特质交互，另列均值及上下一个标准差的条件效应。"
                if rand
                else "观察设计不混用已处理对照做双向固定效应交互，连续调节未估计。"
            ),
            table(11),
        ),
        sec(
            "研究局限与复算",
            [3, 4, 7],
            text(
                "所有结果限于当前模拟样本。研究包内含原始脱敏面板、数据字典、脚本、日志、置换逐次回执与文件校验值。"
            ),
        ),
    ]
    from .support34 import sections34

    sections = sections34(info, sections, sec, text)
    multi_rec = next((r for r in receipts if r.get("tool") == "multi_summary"), None)
    post_rec = next((r for r in receipts if r.get("tool") == "post_desc"), None)
    extra_secs = []
    if multi_rec:
        extra_secs.append(
            sec(
                "全量内禀指标分析（含 BH-FDR 多重检验校正）",
                [int(multi_rec["receipt_id"][1:])],
                text(
                    "系统自动对所有具备事前与事后观测的内禀指标分别运行完整估计与 500 次置换（固定种子 3321807），"
                    "并跨全部可检指标计算 Benjamini–Hochberg FDR q 值与 Holm 校正 p 值。"
                    "无变异、缺少对照或支持不足的指标如实标记拒估，绝不挑拣显著结果。"
                ),
                dict(
                    type="receipt_table",
                    receipt_id=multi_rec["receipt_id"],
                    caption="全量内禀指标汇总表（主估计 / 95% CI / 原始 p / BH-FDR q / 500 置换经验 p）",
                ),
            )
        )
    if post_rec:
        extra_secs.append(
            sec(
                "知晓后事件满意度与条件指标轨迹",
                [int(post_rec["receipt_id"][1:])],
                text(
                    "事件/政策满意度在居民获知前严格保持 NA（不填 0 冒充事前基线），"
                    "此处仅对已获知者（或当轮发言者）逐轮展示描述统计，不进入事前事后 DID 回归。"
                ),
                dict(
                    type="receipt_table",
                    receipt_id=post_rec["receipt_id"],
                    caption="知晓后满意度 / 公开支持 / 信息触达逐轮描述统计",
                ),
            )
        )
    if extra_secs:
        sections = sections[:1] + extra_secs + sections[1:]
    return dict(
        title="原始随机分派与政策响应" if rand else "信息获知与居民响应",
        subtitle="FisherLab · 虚拟社会模拟研究",
        executive_summary=(
            "当前主要分析不可用。" + " ".join(info["errors"])
            if info["errors"]
            else strategy
        ),
        key_findings=[],
        evidence_strength="exploratory",
        sections=sections,
        limitations=[
            "模拟不能推断现实政策因果。",
            "多重探索性比较未调整，不以显著性筛选模型。",
        ],
        next_experiments=["按冻结计划复算并核查收件记录、缺失机制和网络依赖。"],
    )


def bh_fdr(pvals: list[float | None]) -> list[float | None]:
    """Exact Benjamini-Hochberg FDR adjusted q-values preserving None positions."""
    valid = [(i, float(p)) for i, p in enumerate(pvals) if p is not None and math.isfinite(float(p))]
    out: list[float | None] = [None] * len(pvals)
    m = len(valid)
    if not m:
        return out
    valid.sort(key=lambda x: x[1])
    running = 1.0
    for rank_idx in range(m - 1, -1, -1):
        orig_i, pv = valid[rank_idx]
        q = min(1.0, pv * m / (rank_idx + 1))
        running = min(running, q)
        out[orig_i] = round(running, 8)
    return out


def holm_adjust(pvals: list[float | None]) -> list[float | None]:
    """Exact Holm-Bonferroni step-down adjusted p-values preserving None positions."""
    valid = [(i, float(p)) for i, p in enumerate(pvals) if p is not None and math.isfinite(float(p))]
    out: list[float | None] = [None] * len(pvals)
    m = len(valid)
    if not m:
        return out
    valid.sort(key=lambda x: x[1])
    running = 0.0
    for rank_idx, (orig_i, pv) in enumerate(valid):
        adj = min(1.0, pv * (m - rank_idx))
        running = max(running, adj)
        out[orig_i] = round(running, 8)
    return out


def prepare_multi(src: Path, work: Path):
    """Prepare econ_multi.csv with ALL intrinsic pre+post and post-awareness outcomes."""
    meta = json.loads((src / "research.json").read_text(encoding="utf8"))
    plan = meta["plan"]
    rand = plan["design"] == "random"
    at = int(plan["at"])
    raw = readcsv(src / "person_round.csv")
    paths, first, bad, T = _auxiliary_history(src, raw, plan)
    treated = set(plan.get("treated", []))
    comm = {k: j + 1 for j, k in enumerate(sorted({x["community_id"] for x in raw}))}
    keys = [
        "id", "t", "comm", "group0", "post", "g", "aware",
        "y_happiness", "trust_bp", "attitude_bp", "y_impact",
        "y_voice", "y_participation", "y_satisfaction", "y_public", "y_reach",
    ]
    with (work / "econ_multi.csv").open("w", newline="", encoding="utf8") as file:
        writer = csv.writer(file)
        writer.writerow(keys)
        for j, i in enumerate(sorted(paths), 1):
            g = first.get(i, 0) if i not in bad else None
            for t, x in sorted(paths[i].items()):
                hap = num(x.get("happiness_bp"))
                if hap is None:
                    hap = num(x.get("y_happiness"))
                sat = num(x.get("satisfaction_bp"))
                if sat is None:
                    sat = num(x.get("y_satisfaction"))
                # Strictly never emit satisfaction before awareness
                if g is None or not (g and t >= g):
                    sat = None
                writer.writerow([
                    j, t, comm[x["community_id"]], int(i in treated), int(t >= at),
                    g, None if g is None else int(bool(g and t >= g)),
                    hap, num(x.get("trust_bp")), num(x.get("attitude_bp")),
                    num(x.get("y_impact")), num(x.get("y_voice")),
                    num(x.get("y_participation")), sat,
                    num(x.get("y_public")), num(x.get("y_reach")),
                ])
    return dict(design=plan["design"], at=at, head=T, n=len(paths), bad=len(bad))


def battery_multi(sess, root, weight=50):
    """Run full single-outcome battery PLUS multi-outcome intrinsic Stata + 500x perm + BH-FDR."""
    base_pkg = battery(sess, root, "y", weight)
    dst = root / "packages"
    exe = sess.env_info.get("stata_exe")
    if not exe:
        return base_pkg
    if sess._verify_data_hashes():
        raise ValueError("输入快照哈希不一致")
    with tempfile.TemporaryDirectory(dir=sess.runs_dir) as td:
        work = Path(td)
        try:
            meta = prepare_multi(sess.data_dir, work)
        except (ValueError, KeyError):
            sess._record_receipt(tool="multi_summary", purpose="全量内禀指标分析", status="unavailable",
                                 code="", data={"rows": [], "section": "multi_summary"},
                                 warnings=["面板、随机分派或前后期无法核验，已停止扩展推断。"])
            return base_pkg
        code = Path(__file__).with_name("multi_analysis.do").read_text(encoding="utf-8-sig")
        for k, v in dict(
            END=meta["head"],
            AT=meta["at"],
            MAXR=meta["head"],
            RANDOM=int(meta["design"] == "random"),
        ).items():
            code = code.replace("@" + k + "@", str(v))
        (work / "multi_analysis.do").write_text(code, encoding="utf8")
        try:
            subprocess.run(
                [str(exe), "/e", "do", "multi_analysis.do"],
                cwd=work,
                env=_stripped_env({"USERPROFILE": str(Path.home())}, work),
                timeout=360,
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (subprocess.TimeoutExpired, OSError):
            sess._record_receipt(
                tool="multi_summary",
                purpose="全量内禀指标分析（含 BH-FDR）",
                status="unavailable",
                code=code,
                data={"rows": [], "section": "multi_summary"},
                warnings=["全量多指标 Stata 批处理超时或不可用。"],
            )
            return base_pkg
        if not (work / "multi_complete.txt").exists():
            sess._record_receipt(
                tool="multi_summary",
                purpose="全量内禀指标分析（含 BH-FDR）",
                status="unavailable",
                code=code,
                data={"rows": [], "section": "multi_summary"},
                warnings=["全量多指标 Stata 未正常完成。"],
            )
            return base_pkg
        raw_res = readcsv(work / "multi_results.csv") if (work / "multi_results.csv").exists() else []
        rows = []
        for r in raw_res:
            rows.append({
                "outcome": r["outcome"],
                "n": num(r["n"]),
                "units": num(r["units"]),
                "end_r": num(r["end_r"]),
                "coef": num(r["coef"]),
                "se": num(r["se"]),
                "lo": num(r["lo"]),
                "hi": num(r["hi"]),
                "p": num(r["p"]),
                "rc": int(num(r["rc"]) or 0),
                "perm_attempts": int(num(r["perm_attempts"]) or 0),
                "perm_failed": int(num(r["perm_failed"]) or 0),
                "perm_extreme": int(num(r["perm_extreme"]) or 0),
                "perm_p": num(r["perm_p"]),
                "observed_check": num(r["observed_check"]),
                "reason": r.get("reason", ""),
            })
        p_raw = [x["p"] if x["rc"] == 0 else None for x in rows]
        # Check every draw before exposing a distribution or reporting its p-value.
        draws = readcsv(work / "multi_permutations.csv") if (work / "multi_permutations.csv").exists() else []
        distributions = verified_distributions(rows, draws)
        pp_raw = [x["perm_p"] if x["rc"] == 0 else None for x in rows]
        fdr_q = bh_fdr(p_raw)
        holm_p = holm_adjust(p_raw)
        perm_fdr_q = bh_fdr(pp_raw)
        for i, x in enumerate(rows):
            x["fdr_q"] = fdr_q[i]
            x["holm_p"] = holm_p[i]
            x["perm_fdr_q"] = perm_fdr_q[i]
        post_rows = []
        if (work / "post_desc.csv").exists():
            for r in readcsv(work / "post_desc.csv"):
                post_rows.append({
                    k: (r[k] if k == "outcome" else num(r[k]))
                    for k in ("outcome", "round", "n", "mean", "sd", "median", "q25", "q75", "min", "max")
                })
        sess._record_receipt(
            tool="multi_summary",
            purpose="全量内禀指标分析（含 BH-FDR 多重检验校正与 500 次置换）",
            status="ok" if any(x["rc"] == 0 for x in rows) else "unavailable",
            code=code,
            data={
                "rows": rows,
                "section": "multi_summary",
                "engine": "Stata 18 MP",
                "seed": SEED,
                "tested_count": sum(x["p"] is not None for x in rows),
                "distributions": distributions,
                "perm_tested_count": sum(x["perm_p"] is not None for x in rows),
            },
            warnings=[] if any(x["rc"] == 0 for x in rows) else ["当前窗口内无可检内禀指标。"],
        )
        sess._record_receipt(
            tool="post_desc",
            purpose="知晓后满意度与条件指标逐轮描述（未获知严格 NA）",
            status="ok" if post_rows else "unavailable",
            code=code,
            data={"rows": post_rows, "section": "post_desc", "engine": "Stata 18 MP"},
            warnings=[] if post_rows else ["暂无可描述的条件指标观测。"],
        )
        # Augment replication zip with multi-outcome scripts & receipts under fresh SHA-256.
        run_theory_econ(sess, work, meta, exe)
        src_zip = dst / (base_pkg + ".zip")
        if src_zip.is_file():
            extras = {
                name: work / name
                for name in (
                    "multi_analysis.do", "multi_analysis.log", "econ_multi.csv",
                    "multi_results.csv", "multi_permutations.csv", "post_desc.csv",
                    "theory_econ.do", "theory_econ.log", "econ_theory.csv",
                    "theory_robust.csv", "theory_tests.csv", "bacon_diag.csv",
                )
                if (work / name).is_file()
            }
            new_tmp = work / "replication_multi.zip"
            with zipfile.ZipFile(src_zip, "r") as zin, zipfile.ZipFile(new_tmp, "w", 8) as zout:
                hashes = json.loads(zin.read("hashes.json").decode("utf8"))
                for item in zin.namelist():
                    if item != "hashes.json":
                        zout.writestr(item, zin.read(item))
                for k, p in extras.items():
                    zout.write(p, k)
                    hashes[k] = _sha256_file(p)
                zout.writestr("hashes.json", json.dumps(hashes, ensure_ascii=False, indent=1))
            digest = _sha256_file(new_tmp)
            os.replace(new_tmp, dst / (digest + ".zip"))
            return digest
    return base_pkg


def prepare_theory_panel(src: Path, work: Path, meta: dict) -> dict:
    """Build econ_theory.csv for cross-estimator robustness & ALL 8 theory-specific Stata tests."""
    raw = readcsv(src / "person_round.csv")
    static = {p["person_id"]: p for p in readcsv(src / "person_static.csv")}
    meta_r = json.loads((src / "research.json").read_text(encoding="utf8"))
    plan = meta_r["plan"]
    primary_dep = "y"
    treated = set(plan.get("treated", []))
    at = int(plan["at"])
    comm = {k: j + 1 for j, k in enumerate(sorted({x["community_id"] for x in raw}))}
    paths, first, bad, _ = _auxiliary_history(src, raw, plan)
    # Precompute circle majority sign among aware residents per (community, round)
    circle_sign: dict[tuple[str, int], int] = defaultdict(int)
    for i, a in paths.items():
        if i in bad:
            continue
        for t, x in a.items():
            g = first.get(i, 0)
            att = num(x.get("attitude_bp"))
            if g and t >= g and att is not None:
                circle_sign[(x["community_id"], t)] += (att > 5000) - (att < 5000)
    # Standardized trait centers across static panel (safe scaling to SD=1 or /1000)
    def zmap(col: str) -> dict[str, float | None]:
        vals = [num(s.get(col)) for s in static.values() if num(s.get(col)) is not None]
        if len(vals) < 2:
            return {k: 0.0 for k in static}
        mu = sum(vals) / len(vals)
        var = sum((v - mu) ** 2 for v in vals) / len(vals)
        sd = math.sqrt(var) if var > 1e-12 else 1.0
        return {k: (None if num(s.get(col)) is None else (num(s.get(col)) - mu) / sd) for k, s in static.items()}

    cost_z = zmap("cost_sensitivity")
    dig_z = zmap("digital_access")
    peer_z = zmap("peer_sensitivity")
    ver_z = zmap("verify_tendency")
    # Use peer_sensitivity as isolation sensitivity proxy when dedicated field is absent
    iso_z = zmap("isolation_sensitivity") if any(s.get("isolation_sensitivity") for s in static.values()) else peer_z

    keys = [
        "id", "t", "comm", "group0", "post", "g", "aware", "out",
        "attitude_bp", "trust_bp", "expressed", "completed", "queued", "blocked", "acted",
        "peer_exposure", "indirect_first", "fixed_stance", "minor_flag",
        "has_docs", "cost_c", "digital_c", "peer_c", "verify_c", "iso_c",
        "att_delta", "att_dist_delta", "extreme_delta",
    ]
    with (work / "econ_theory.csv").open("w", newline="", encoding="utf8") as fh:
        wr = csv.writer(fh)
        wr.writerow(keys)
        for j, i in enumerate(sorted(paths), 1):
            g = first.get(i, 0) if i not in bad else None
            st0 = paths[i].get(0, {})
            att0 = num(st0.get("attitude_bp"))
            dist0 = abs(att0 - 5000.0) if att0 is not None else None
            ext0 = int(dist0 >= 3000.0) if dist0 is not None else None
            sp = static.get(i, {})
            hd = num(sp.get("has_docs"))
            if hd is None:
                hd = 1.0 if str(sp.get("has_docs")).lower() == "true" else 0.0 if str(sp.get("has_docs")).lower() == "false" else None
            first_row = paths[i].get(g, {}) if g else {}
            fs = str(first_row.get("first_source") or "")
            ind_first = 1 if fs == "indirect" else 0 if fs == "direct" else None
            for t, x in sorted(paths[i].items()):
                att = num(x.get("attitude_bp"))
                aware = None if g is None else int(bool(g and t >= g))
                cs = circle_sign[(x["community_id"], t)]
                side = 0 if att is None else ((att > 5000) - (att < 5000))
                minor = (1 if cs * side < 0 else 0) if (aware == 1 and side != 0 and cs != 0) else None
                svc = str(x.get("service_state") or "")
                blk = 1 if svc == "blocked" else 0
                cmp_ = num(x.get("completed")) or 0.0
                que = num(x.get("queued")) or 0.0
                acted = 1 if (cmp_ >= 1 or que >= 1 or svc in ("applied", "completed")) else 0
                fxd = 1 if str(x.get("fixed") or "").lower() in ("1", "true") else 0
                dist = abs(att - 5000.0) if att is not None else None
                ext = int(dist >= 3000.0) if dist is not None else None
                wr.writerow([
                    j, t, comm[x["community_id"]], int(i in treated), int(t >= at),
                    g, aware, num(x.get(primary_dep)),
                    att, num(x.get("trust_bp")), num(x.get("expressed")),
                    cmp_, que, blk, acted,
                    num(x.get("peer_exposure")), ind_first, fxd, minor,
                    hd, cost_z.get(i), dig_z.get(i), peer_z.get(i), ver_z.get(i), iso_z.get(i),
                    None if (att is None or att0 is None) else att - att0,
                    None if (dist is None or dist0 is None) else dist - dist0,
                    None if (ext is None or ext0 is None) else ext - ext0,
                ])
    return {"keys": keys}


def run_theory_econ(sess, work: Path, meta: dict, exe) -> None:
    """Execute theory_econ.do and attach receipts R14 (robust_estimators), R15 (theory_tests), R16 (bacon_diag)."""
    if not exe:
        return
    try:
        prepare_theory_panel(sess.data_dir, work, meta)
        code = Path(__file__).with_name("theory_econ.do").read_text(encoding="utf-8-sig")
        for k, v in dict(
            END=meta["head"],
            AT=meta["at"],
            RANDOM=int(meta["design"] == "random"),
        ).items():
            code = code.replace("@" + k + "@", str(v))
        (work / "theory_econ.do").write_text(code, encoding="utf8")
        subprocess.run(
            [str(exe), "/e", "do", "theory_econ.do"],
            cwd=work,
            env=_stripped_env({"USERPROFILE": str(Path.home())}, work),
            timeout=240,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (subprocess.TimeoutExpired, OSError, ValueError, KeyError) as exc:
        for tool, purpose, sec in (
            ("robust_estimators", "多估计量交叉稳健性检验", "robust_estimators"),
            ("theory_tests", "八大理论专项机制检验", "theory_tests"),
            ("bacon_diag", "Goodman-Bacon 权重分解诊断", "bacon_diag"),
        ):
            sess._record_receipt(
                tool=tool, purpose=purpose, status="unavailable", code="",
                data={"rows": [], "section": sec, "engine": "Stata 18 MP"},
                warnings=[f"理论与多估计量扩展未完成：{str(exc)[:100]}"],
            )
        return
    if not (work / "theory_complete.txt").exists():
        for tool, purpose, sec in (
            ("robust_estimators", "多估计量交叉稳健性检验", "robust_estimators"),
            ("theory_tests", "八大理论专项机制检验", "theory_tests"),
            ("bacon_diag", "Goodman-Bacon 权重分解诊断", "bacon_diag"),
        ):
            sess._record_receipt(
                tool=tool, purpose=purpose, status="unavailable", code=code,
                data={"rows": [], "section": sec, "engine": "Stata 18 MP"},
                warnings=["theory_econ.do 未正常完成，请查阅 logs。"],
            )
        return

    def _parse(name: str, str_cols: set[str]) -> list[dict]:
        p = work / name
        if not p.is_file():
            return []
        return [{k: (v if k in str_cols else num(v)) for k, v in r.items()} for r in readcsv(p)]

    rob_rows = _parse("theory_robust.csv", {"estimator", "outcome", "term", "reason"})
    th_rows = _parse("theory_tests.csv", {"test_id", "theory_id", "outcome", "term", "reason"})
    bc_rows = _parse("bacon_diag.csv", {"comp_type", "reason"})
    sess._record_receipt(
        tool="robust_estimators",
        purpose="多估计量交叉稳健性检验（CS / BJS / SA / TWFE）",
        status="ok" if any((r.get("rc") or 0) == 0 for r in rob_rows) else "unavailable",
        code=code,
        data={"rows": rob_rows, "section": "robust_estimators", "engine": "Stata 18 MP"},
        warnings=[] if any((r.get("rc") or 0) == 0 for r in rob_rows) else ["当前样本无可用交叉稳健性估计。"],
    )
    sess._record_receipt(
        tool="theory_tests",
        purpose="八大经典理论专项机制计量检验",
        status="ok" if any((r.get("rc") or 0) == 0 for r in th_rows) else "unavailable",
        code=code,
        data={"rows": th_rows, "section": "theory_tests", "engine": "Stata 18 MP"},
        warnings=[] if any((r.get("rc") or 0) == 0 for r in th_rows) else ["暂无满足观测与变异条件的理论专项检验。"],
    )
    sess._record_receipt(
        tool="bacon_diag",
        purpose="Goodman-Bacon 交错处理权重分解诊断",
        status="ok" if any((r.get("rc") or 0) == 0 for r in bc_rows) else "unavailable",
        code=code,
        data={"rows": bc_rows, "section": "bacon_diag", "engine": "Stata 18 MP"},
        warnings=[] if any((r.get("rc") or 0) == 0 for r in bc_rows) else ["需观察设计下至少 2 个处理队列方可运行 Goodman-Bacon 分解。"],
    )


def verified_distributions(rows, draws):
    """Fail closed on incomplete, duplicated, mismatched or failed Stata trials."""
    import math
    groups = {}
    for d in draws:
        groups.setdefault(d.get("outcome"), []).append(d)
    out = {}
    for r in rows:
        if r["rc"] or r["perm_p"] is None:
            r["perm_p"] = None
            continue
        ds = groups.get(r["outcome"], [])
        obs = r.get("observed_check")
        try:
            values = [float(d["estimate"]) for d in ds]
            extreme = sum(abs(x) >= abs(obs) - 1e-10 * max(1, abs(obs)) for x in values)
            ok = (len(ds) == r["perm_attempts"] == 500 and r["perm_failed"] == 0
                  and r["reason"] == "ok" and math.isfinite(obs)
                  and math.isclose(obs, r["coef"], rel_tol=1e-6, abs_tol=1e-6)
                  and all(math.isfinite(x) for x in values)
                  and all(int(d["attempt"]) == i and int(d["rng_seed"]) == SEED
                          and float(d["failed"]) == 0
                          and math.isclose(float(d["observed"]), obs, rel_tol=1e-9, abs_tol=1e-9)
                          for i, d in enumerate(ds, 1))
                  and extreme == r["perm_extreme"]
                  and abs((1 + extreme) / 501 - r["perm_p"]) < 1e-10)
        except (TypeError, ValueError, KeyError, OverflowError):
            ok = False
        if ok:
            out[r["outcome"]] = values
        else:
            r.update(perm_p=None, reason="perm_mismatch")
    return out
