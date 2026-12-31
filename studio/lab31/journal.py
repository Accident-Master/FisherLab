"""Shared receipt-based plots. Local vector markup only, no embedded external assets."""
import html
import math
import re
from .evidence_ledger import OUTCOME_LABELS


def plot(title,w,h,parts):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="{html.escape(title)}">'
            f'<rect x="0" y="0" width="{w}" height="{h}" fill="#fff"/>' + "".join(parts)+"</svg>")


def label(x,y,text,size=12,anchor="middle",weight="normal"):
    return (f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" text-anchor="{anchor}" '
            f'font-family="Times New Roman, SimSun, serif" fill="#151515" font-weight="{weight}">{html.escape(text)}</text>')


def line(x,y,u,v,color="#222",width=1):
    return f'<line x1="{x:.2f}" y1="{y:.2f}" x2="{u:.2f}" y2="{v:.2f}" stroke="{color}" stroke-width="{width}"/>'


def event_points(rows, at):
    """Return the Stata time terms only. Never infer a CS estimate from a missing row."""
    entries = []
    for row in rows:
        m = re.fullmatch(r"(Tm|Tp|evt)([0-9]+)", str(row.get("term")))
        if not m:
            continue
        kind, num = m.groups()
        t = int(num) - int(at) if kind == "evt" else int(num) * (-1 if kind == "Tm" else 1)
        ref = t == -1 and not row.get("rc") and row.get("coef") == 0 and row.get("se") is None
        entries.append((t, dict(row, is_ref=ref)))
    # analysis.do drops exactly evt(at-1) for random ITT. csdid supplies its own base.
    if (at and int(at) > 0 and not any(k == -1 for k, _ in entries)
            and any(a["term"].startswith("evt") and not a.get("rc") and a.get("coef") is not None for _, a in entries)):
        entries.append((-1, dict(term="ref(-1)", coef=0.0, is_ref=True)))
    return sorted(entries, key=lambda item: item[0])


def event_svg(rows,at):
    pts = []
    for t, row in event_points(rows, at):
        if row.get("rc") or row.get("coef") is None:
            continue
        low, high = row.get("lo"), row.get("hi")
        if row["is_ref"] or low is None or high is None:
            low = high = None
        pts.append((t, row["coef"], low, high, row["is_ref"]))
    if not pts:
        return ""
    start,end=min(v[0] for v in pts),max(v[0] for v in pts)
    start,end=min(start,0),max(end,0)
    limits = [0.0] + [v for pt in pts for v in pt[1:4] if v is not None]
    lo, hi = min(limits), max(limits)
    if hi <= lo:
        lo, hi = -1, 1
    pad=(hi-lo)*0.08
    lo-=pad; hi+=pad
    x=lambda t:76+(t-start+.5)*556/(end-start+1)
    y=lambda v:198-158*(v-lo)/(hi-lo)
    cutoff_t=-0.5 if any(v[0]<0 for v in pts) else 0.0
    cx=x(cutoff_t)
    parts=[]
    if any(v[0]<0 for v in pts):
        parts.append(f'<rect x="76" y="24" width="{max(0.0,cx-76):.2f}" height="184" fill="#f5f5f5" stroke="none"/>')
    parts+=[
        f'<rect x="76" y="24" width="556" height="184" fill="none" stroke="#222" stroke-width="0.9"/>',
        f'<line x1="76" y1="{y(0):.2f}" x2="632" y2="{y(0):.2f}" stroke="#888" stroke-width="0.9" stroke-dasharray="4 3"/>',
        f'<line x1="{cx:.2f}" y1="24" x2="{cx:.2f}" y2="208" stroke="#555" stroke-width="1.0" stroke-dasharray="4 3"/>',
    ]
    if cx-76>=68:
        parts.append(label((76+cx)/2,16,"事前趋势（Pre）",11,"middle","bold"))
    if 632-cx>=68:
        parts.append(label((cx+632)/2,16,"冲击后（Post）",11,"middle","bold"))
    for i in range(5):
        tick=lo+(hi-lo)*i/4
        parts += [label(69,y(tick)+4,f"{tick:.4g}",11,"end"),line(72,y(tick),76,y(tick))]
    step=max(1,math.ceil((end-start+1)/16))
    for t in range(start,end+1):
        if t%step==0 or t==-1 or t==0:
            lbl=f"{t:+d}" if t>0 else str(t)
            parts.append(label(x(t),226,lbl,11))
    # Preserve breaks for failed or missing estimates.
    conn_d=" ".join(f"{'L' if idx and pts[idx-1][0]+1==t else 'M'}{x(t):.2f} {y(beta):.2f}" for idx,(t,beta,_,_,_) in enumerate(pts))
    parts.append(f'<path d="{conn_d}" fill="none" stroke="#111" stroke-width="1.6"/>')
    for t,beta,low,high,is_ref in pts:
        if low is not None:
            parts.append(line(x(t),y(low),x(t),y(high),"#333",1.2))
            for v in (low,high):
                parts.append(line(x(t)-4,y(v),x(t)+4,y(v),"#333",1.0))
        if not is_ref:
            parts.append(f'<circle cx="{x(t):.2f}" cy="{y(beta):.2f}" r="3.6" fill="#111" stroke="#111" stroke-width="1.0"/>')
        else:
            parts.append(f'<circle cx="{x(t):.2f}" cy="{y(beta):.2f}" r="4.0" fill="#fff" stroke="#111" stroke-width="1.4"/>')
    parts.append(label(354,249,"相对轮次（0 为冲击当轮；空心点表示归一化基准；仅连接相邻可估计期）",11.5))
    return plot("事件研究估计及逐点置信区间（Pre 与 Post 连线）",660,260,parts)


def permutation_panels(rows,draws,main):
    panels=[(OUTCOME_LABELS.get(r["outcome"],r["outcome"]),draws.get(r["outcome"],[]),
             r.get("observed_check"),r.get("perm_p")) for r in rows if draws]
    if not panels and main.get("p") is not None:
        panels=[("主要结果",main.get("values",[]),main.get("observed"),main["p"])]
    if not any(len(v)==500 and p is not None for _,v,_,p in panels):
        return ""
    cols=min(2,len(panels))
    parts=[]
    for i,(title,values,obs,p) in enumerate(panels):
        a,b=(i%cols)*366+3,(i//cols)*195+3
        parts.extend([f'<rect x="{a}" y="{b}" width="354" height="181" fill="none" stroke="#999" stroke-width="0.75"/>',
                      label(a+9,b+18,title,13,"start","bold")])
        if len(values)!=500 or obs is None or p is None:
            parts.append(label(a+177,b+98,"无完整可核验的置换结果",13))
            continue
        lo,hi=min(min(values),obs),max(max(values),obs)
        span=hi-lo or max(abs(obs)*.05,1)
        lo-=.08*span
        hi+=.08*span
        sx=lambda v:a+23+310*(v-lo)/(hi-lo)
        avg=sum(values)/500
        sd=math.sqrt(sum((z-avg)**2 for z in values)/499)
        bandwidth=1.06*sd*500**-.2
        parts += [line(a+23,b+28,a+23,b+136),line(a+23,b+136,a+333,b+136)]
        if bandwidth>1e-12:
            grid=[lo+(hi-lo)*j/180 for j in range(181)]
            kernel=[sum(math.exp(-.5*((v-z)/bandwidth)**2) for z in values) for v in grid]
            peak=max(kernel)
            if peak>0:
                path=" ".join(f"{'L' if j else 'M'}{sx(v):.2f} {b+135-102*kernel[j]/peak:.2f}" for j,v in enumerate(grid))
                parts.append(f'<path d="{path}" fill="none" stroke="#111" stroke-width="1.6"/>')
        else:
            parts.append(label(a+173,b+81,"置换值无变异，未绘制密度",12))
        for pos in sorted({round(sx(z),1) for z in values}):
            parts.append(line(pos,b+131,pos,b+135,"#777",.65))
        parts.append(line(sx(obs),b+27,sx(obs),b+136,"#111",1.2))
        for frac in (0,.5,1):
            v=lo+frac*(hi-lo)
            parts.append(label(sx(v),b+151,f"{v:.3g}",10.5))
        parts.append(label(a+23,b+172,f"原估计 = {obs:.4g}     经验 p = {p:.4f}",12,"start"))
    return plot("安慰剂检验分布",366*cols,195*math.ceil(len(panels)/cols),parts)

