"""Pure-Python monochrome academic SVG figures modeled after 《中国行政管理》 print style.

Design cues matched to reference manuscript:
- Pure white background, crisp black/grayscale strokes (#000000 / #333333 / #666666 / #999999),
  dashed vertical line for true observed estimate (just like Fig. 2 安慰剂检验).
- Times New Roman + SimSun serif font stack for numbers, axes, and labels.
- No redundant internal titles (journal captions sit centered BELOW each figure).
- Zero external dependencies (no matplotlib required).
"""

from __future__ import annotations

import html
import math
from .journal import event_svg, permutation_panels
from typing import Any

from .evidence_ledger import OUTCOME_LABELS, fmt_num, fmt_p

_FONT = "font-family=\"'Times New Roman','SimSun','宋体',serif\""


def _esc(s: Any) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def forest_multi_svg(multi_rows: list[dict[str, Any]]) -> str:
    """Monochrome forest plot of standardized z = beta / SE with 95% CI bars."""
    valid = [
        r for r in multi_rows
        if (r.get("rc") or 0) == 0 and r.get("coef") is not None and r.get("se") and r.get("lo") is not None and r.get("hi") is not None
    ]
    if not valid:
        return ""
    pts = []
    for r in valid:
        se = float(r["se"])
        if se <= 1e-12:
            continue
        z = float(r["coef"]) / se
        pts.append({
            "label": OUTCOME_LABELS.get(str(r["outcome"]), str(r["outcome"])),
            "z": z,
            "lo": float(r["lo"]) / se,
            "hi": float(r["hi"]) / se,
            "coef": float(r["coef"]),
            "q": r.get("fdr_q"),
            "pp": r.get("perm_p"),
        })
    if not pts:
        return ""
    lo = min(-2.5, *(p["lo"] for p in pts))
    hi = max(2.5, *(p["hi"] for p in pts))
    span = hi - lo or 1.0
    w, row_h = 730, 40
    h = 72 + len(pts) * row_h
    left, right, top, bot = 165, 495, 22, h - 38

    def sx(v: float) -> float:
        return left + (right - left) * (v - lo) / span

    elems = [
        f'<rect x="0" y="0" width="{w}" height="{h}" fill="#ffffff"/>',
        f'<rect x="{left}" y="{top}" width="{right - left}" height="{bot - top}" fill="none" stroke="#000000" stroke-width="0.9"/>',
        f'<line x1="{sx(0):.1f}" y1="{top}" x2="{sx(0):.1f}" y2="{bot}" stroke="#000000" stroke-width="1" stroke-dasharray="4 3"/>',
        f'<line x1="{sx(-1.96):.1f}" y1="{top}" x2="{sx(-1.96):.1f}" y2="{bot}" stroke="#aaaaaa" stroke-width="0.7" stroke-dasharray="2 3"/>',
        f'<line x1="{sx(1.96):.1f}" y1="{top}" x2="{sx(1.96):.1f}" y2="{bot}" stroke="#aaaaaa" stroke-width="0.7" stroke-dasharray="2 3"/>',
        f'<text x="{sx(0):.1f}" y="{bot + 16}" text-anchor="middle" font-size="11" fill="#000000" {_FONT}>0</text>',
        f'<text x="{sx(-1.96):.1f}" y="{bot + 16}" text-anchor="middle" font-size="10" fill="#444444" {_FONT}>−1.96</text>',
        f'<text x="{sx(1.96):.1f}" y="{bot + 16}" text-anchor="middle" font-size="10" fill="#444444" {_FONT}>+1.96</text>',
        f'<text x="{(left + right) / 2:.1f}" y="{h - 6}" text-anchor="middle" font-size="11" fill="#000000" {_FONT}>估计值及 95% 区间 ÷ 标准误</text>',
        f'<text x="{right + 12}" y="{top - 6}" font-size="10.5" font-weight="bold" fill="#000000" {_FONT}>β / FDR q / 置换 p</text>',
    ]
    for i, p in enumerate(pts):
        y = top + 22 + i * row_h
        sig = p["q"] is not None and float(p["q"]) < 0.05
        elems.append(f'<text x="{left - 10}" y="{y + 4}" text-anchor="end" font-size="11.5" fill="#000000" {_FONT}>{_esc(p["label"])}</text>')
        elems.append(f'<line x1="{sx(p["lo"]):.1f}" y1="{y}" x2="{sx(p["hi"]):.1f}" y2="{y}" stroke="#000000" stroke-width="1.3"/>')
        elems.append(f'<line x1="{sx(p["lo"]):.1f}" y1="{y - 4}" x2="{sx(p["lo"]):.1f}" y2="{y + 4}" stroke="#000000" stroke-width="1.1"/>')
        elems.append(f'<line x1="{sx(p["hi"]):.1f}" y1="{y - 4}" x2="{sx(p["hi"]):.1f}" y2="{y + 4}" stroke="#000000" stroke-width="1.1"/>')
        fill = "#000000" if sig else "#ffffff"
        elems.append(f'<circle cx="{sx(p["z"]):.1f}" cy="{y}" r="4" fill="{fill}" stroke="#000000" stroke-width="1.2"/>')
        info_txt = f'β={fmt_num(p["coef"], 2)}  q={fmt_p(p["q"])}  p={fmt_p(p["pp"])}'
        elems.append(f'<text x="{right + 12}" y="{y + 4}" font-size="11.5" fill="#222222" {_FONT}>{_esc(info_txt)}</text>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="全量内禀指标森林图">{"".join(elems)}</svg>'


def placebo_perm_svg(perm):
    return permutation_panels([],{},perm)


def spiral_gap_svg(soc_series: list[dict[str, Any]]) -> str:
    """Monochrome line chart comparing majority vs minority speaking rates."""
    rows = [r for r in soc_series if (r.get("minor") or 0) > 0 or (r.get("major") or 0) > 0]
    if len(rows) < 2:
        return ""
    w, h = 660, 224
    left, right, top, bot = 54, 634, 24, 178
    rs = [int(r.get("round", 0)) for r in rows]
    rmin, rmax = min(rs), max(rs)
    rspan = max(1, rmax - rmin)

    def sx(rv: int) -> float:
        return left + (right - left) * (rv - rmin) / rspan

    def sy(rate: float) -> float:
        return bot - (bot - top) * max(0.0, min(1.0, rate))

    def path_of(key_num: str, key_den: str):
        pts, dots, started = [], [], False
        for r in rows:
            den = int(r.get(key_den) or 0)
            if den <= 0:
                started = False
                continue
            val = int(r.get(key_num) or 0) / den
            x, y = sx(int(r["round"])), sy(val)
            pts.append(f"{'L' if started else 'M'}{x:.1f} {y:.1f}")
            dots.append((x, y))
            started = True
        return " ".join(pts), dots

    p_maj, d_maj = path_of("major_speech", "major")
    p_min, d_min = path_of("minor_speech", "minor")
    elems = [
        f'<rect x="0" y="0" width="{w}" height="{h}" fill="#fff"/>',
        f'<rect x="{left}" y="{top}" width="{right - left}" height="{bot - top}" fill="none" stroke="#000000" stroke-width="0.9"/>',
    ]
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        yy = sy(frac)
        elems.append(f'<line x1="{left}" y1="{yy:.1f}" x2="{right}" y2="{yy:.1f}" stroke="#e5e5e5" stroke-width="0.6"/>')
        elems.append(f'<text x="{left - 7}" y="{yy + 3.5:.1f}" text-anchor="end" font-size="10.5" fill="#000000" {_FONT}>{int(frac * 100)}%</text>')
    for rv in rs[::max(1, math.ceil(len(rs)/16))]:
        elems.append(f'<text x="{sx(rv):.1f}" y="{bot + 16}" text-anchor="middle" font-size="10.5" fill="#000000" {_FONT}>R{rv}</text>')
    if p_maj:
        elems.append(f'<path d="{p_maj}" fill="none" stroke="#000000" stroke-width="1.6"/>')
        for x, y in d_maj:
            elems.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.2" fill="#000000"/>')
    if p_min:
        elems.append(f'<path d="{p_min}" fill="none" stroke="#444444" stroke-width="1.4" stroke-dasharray="5 3"/>')
        for x, y in d_min:
            elems.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.2" fill="#ffffff" stroke="#000000" stroke-width="1.1"/>')
    elems.append(f'<line x1="{right - 196}" y1="12" x2="{right - 172}" y2="12" stroke="#000000" stroke-width="1.6"/>')
    elems.append(f'<text x="{right - 168}" y="16" font-size="10.5" fill="#000000" {_FONT}>多数派表达率</text>')
    elems.append(f'<line x1="{right - 92}" y1="12" x2="{right - 68}" y2="12" stroke="#444444" stroke-width="1.4" stroke-dasharray="5 3"/>')
    elems.append(f'<text x="{right - 64}" y="16" font-size="10.5" fill="#000000" {_FONT}>少数派表达率</text>')
    elems.append(f'<text x="{(left + right) / 2:.1f}" y="{h - 10}" text-anchor="middle" font-size="10.5" fill="#000000" {_FONT}>轮次（仅统计各圈已知晓有效私态且非平局居民）</text>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="沉默的螺旋：多数派与少数派表达率对比">{"".join(elems)}</svg>'


def polarization_dist_svg(soc_series: list[dict[str, Any]]) -> str:
    """Monochrome grouped bar chart comparing R0 baseline vs final round attitude distribution."""
    if not soc_series:
        return ""
    a, b = soc_series[0], soc_series[-1]
    da, db = a.get("distribution") or [], b.get("distribution") or []
    if len(da) != 5 or len(db) != 5:
        return ""
    peak = max(*da, *db, 1) * 1.15
    w, h = 660, 224
    left, right, top, bot = 52, 634, 24, 174
    elems = [
        f'<rect x="0" y="0" width="{w}" height="{h}" fill="#fff"/>',
        f'<rect x="{left}" y="{top}" width="{right - left}" height="{bot - top}" fill="none" stroke="#000000" stroke-width="0.9"/>',
    ]
    labels = ("0–2000", "2000–4000", "4000–6000", "6000–8000", "8000–10000")
    step = (right - left) / 5.0
    for i, lab in enumerate(labels):
        va, vb = int(da[i]), int(db[i])
        ha = va * (bot - top) / peak
        hb = vb * (bot - top) / peak
        cx = left + (i + 0.5) * step
        elems.append(f'<rect x="{cx - 31:.1f}" y="{bot - ha:.1f}" width="29" height="{ha:.1f}" fill="#d9d9d9" stroke="#000000" stroke-width="0.7"/>')
        elems.append(f'<text x="{cx - 16.5:.1f}" y="{bot - ha - 4:.1f}" text-anchor="middle" font-size="10" fill="#000000" {_FONT}>{va}</text>')
        elems.append(f'<rect x="{cx + 2:.1f}" y="{bot - hb:.1f}" width="29" height="{hb:.1f}" fill="#4d4d4d" stroke="#000000" stroke-width="0.7"/>')
        elems.append(f'<text x="{cx + 16.5:.1f}" y="{bot - hb - 4:.1f}" text-anchor="middle" font-size="10" fill="#000000" {_FONT}>{vb}</text>')
        elems.append(f'<text x="{cx:.1f}" y="{bot + 16}" text-anchor="middle" font-size="10" fill="#000000" {_FONT}>{lab}</text>')
    elems.append(f'<rect x="{right - 152}" y="7" width="10" height="10" fill="#d9d9d9" stroke="#000000" stroke-width="0.7"/>')
    elems.append(f'<text x="{right - 138}" y="16" font-size="10.5" fill="#000000" {_FONT}>R{a.get("round")} 基线</text>')
    elems.append(f'<rect x="{right - 72}" y="7" width="10" height="10" fill="#4d4d4d" stroke="#000000" stroke-width="0.7"/>')
    elems.append(f'<text x="{right - 58}" y="16" font-size="10.5" fill="#000000" {_FONT}>R{b.get("round")} 期末</text>')
    elems.append(f'<text x="{(left + right) / 2:.1f}" y="{h - 10}" text-anchor="middle" font-size="10.5" fill="#000000" {_FONT}>私下态度分值区间（基点；纵轴为人数）</text>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="态度分布基线与期末对比">{"".join(elems)}</svg>'


def post_satisfaction_svg(post_rows: list[dict[str, Any]]) -> str:
    """Monochrome mean ± 1 SD error-bar trajectory for post-awareness satisfaction."""
    rows = sorted(
        [r for r in post_rows if r.get("outcome") == "y_satisfaction" and r.get("mean") is not None and (r.get("n") or 0) > 0],
        key=lambda x: int(x.get("round") or 0),
    )
    if len(rows) < 2:
        return ""
    w, h = 660, 224
    left, right, top, bot = 56, 634, 18, 174
    rs = [int(r["round"]) for r in rows]
    rmin, rmax = min(rs), max(rs)
    rspan = max(1, rmax - rmin)
    vals = [float(r["mean"]) for r in rows]
    sds = [float(r.get("sd") or 0) for r in rows]
    lo = min(m - s for m, s in zip(vals, sds)) - 300
    hi = max(m + s for m, s in zip(vals, sds)) + 300
    span = max(100.0, hi - lo)

    def sx(rv: int) -> float:
        return left + (right - left) * (rv - rmin) / rspan

    def sy(v: float) -> float:
        return bot - (bot - top) * (v - lo) / span

    line_d = " ".join(f"{'L' if i else 'M'}{sx(int(r['round'])):.1f} {sy(float(r['mean'])):.1f}" for i, r in enumerate(rows))
    elems = [
        f'<rect x="0" y="0" width="{w}" height="{h}" fill="#fff"/>',
        f'<rect x="{left}" y="{top}" width="{right - left}" height="{bot - top}" fill="none" stroke="#000000" stroke-width="0.9"/>',
    ]
    for frac in (0.0, 0.5, 1.0):
        val = lo + frac * span
        yy = sy(val)
        elems.append(f'<line x1="{left}" y1="{yy:.1f}" x2="{right}" y2="{yy:.1f}" stroke="#e5e5e5" stroke-width="0.6"/>')
        elems.append(f'<text x="{left - 7}" y="{yy + 3.5:.1f}" text-anchor="end" font-size="10.5" fill="#000000" {_FONT}>{val:.0f}</text>')
    for r in rows:
        x = sx(int(r["round"]))
        m = float(r["mean"])
        s = float(r.get("sd") or 0)
        y1, y2 = sy(m - s), sy(m + s)
        elems.append(f'<line x1="{x:.1f}" y1="{y1:.1f}" x2="{x:.1f}" y2="{y2:.1f}" stroke="#666666" stroke-width="1.1"/>')
        elems.append(f'<line x1="{x - 4:.1f}" y1="{y1:.1f}" x2="{x + 4:.1f}" y2="{y1:.1f}" stroke="#666666" stroke-width="1.0"/>')
        elems.append(f'<line x1="{x - 4:.1f}" y1="{y2:.1f}" x2="{x + 4:.1f}" y2="{y2:.1f}" stroke="#666666" stroke-width="1.0"/>')
        elems.append(f'<circle cx="{x:.1f}" cy="{sy(m):.1f}" r="3.4" fill="#000000"/>')
        elems.append(f'<text x="{x:.1f}" y="{bot + 16}" text-anchor="middle" font-size="10.5" fill="#000000" {_FONT}>R{int(r["round"])}</text>')
        elems.append(f'<text x="{x:.1f}" y="{bot + 30}" text-anchor="middle" font-size="9.5" fill="#444444" {_FONT}>n={int(r["n"])}</text>')
    elems.append(f'<path d="{line_d}" fill="none" stroke="#000000" stroke-width="1.6"/>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="知晓后事件满意度均值与标准差轨迹">{"".join(elems)}</svg>'
