"""Compilable LaTeX (ctexart + booktabs), BibTeX, and Quarto (.qmd) bundle exporter (V3.4.3)."""

from __future__ import annotations

import io
from .paper_media import raster, figure_source
import zipfile
from typing import Any

_TEX_MAP = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


def _tex(s: Any) -> str:
    txt = str(s if s is not None else "")
    return "".join(_TEX_MAP.get(ch, ch) for ch in txt)


def build_bibtex(er: dict[str, Any]) -> str:
    bib = (er.get("report") or {}).get("references") or []
    return "\n\n".join(str(x.get("bibtex") or "") for x in bib if x.get("bibtex")) + ("\n" if bib else "")


def _receipts(er):
    return {r["receipt_id"]:r.get("data") or {} for r in er.get("receipts",[])}


def build_latex(er: dict[str, Any]) -> str:
    paper = er.get("report") or {}
    style = "apa" if (paper.get("cite_style") == "apa") else "gb"
    title = _tex(paper.get("title") or "FisherLab 计算社会科学模拟研究报告")
    subtitle = _tex(paper.get("subtitle") or "")
    abstract = _tex(paper.get("abstract") or paper.get("executive_summary") or "")
    kws = "；".join(_tex(k) for k in (paper.get("keywords") or []))

    fig_no = 0
    lines = [
        r"\documentclass[10.5pt,a4paper]{ctexart}",
        r"\usepackage[top=2.54cm,bottom=2.54cm,left=2.5cm,right=2.5cm]{geometry}",
        r"\usepackage{booktabs,graphicx,caption,array,longtable}",
        r"\usepackage{amsmath,amssymb}",
        r"\usepackage[colorlinks=false,pdfborder={0 0 0}]{hyperref}",
        r"\linespread{1.3}",
        r"\title{\textbf{\songti\zihao{2}" + title + r"}\\[0.4em]\heiti\zihao{3} " + subtitle + r"}",
        r"\author{}",
        r"\date{}",
        r"\begin{document}",
        r"\maketitle",
        r"\vspace{-2em}",
        r"\noindent\textbf{[摘\quad 要]}\ " + abstract + r"\par",
        r"\noindent\textbf{[关键词]}\ " + kws + r"\par" if kws else "",
        r"\noindent\textbf{[数据属性]}\ 虚拟社会模拟（合成数据，不可推断现实因果）\vspace{1em}\par",
        "",
    ]

    for sec in paper.get("sections") or []:
        lines.append(r"\section*{" + _tex(sec.get("heading") or "") + r"}")
        for blk in sec.get("blocks") or []:
            bt = blk.get("type")
            if bt == "p":
                lines.append(_tex(blk.get("text") or "") + "\n")
            elif bt == "list":
                lines.append(r"\begin{itemize}")
                for item in blk.get("items") or []:
                    lines.append(r"  \item " + _tex(item))
                lines.append(r"\end{itemize}" + "\n")
            elif bt == "callout":
                lines.append(r"\begin{quote}\textbf{" + _tex(blk.get("title") or "说明") + r"：}" + _tex(blk.get("text") or "") + r"\end{quote}" + "\n")
            elif bt == "quote":
                lines.append(r"\begin{quote}\emph{“" + _tex(blk.get("text") or "") + r"”}\hfill --- " + _tex(blk.get("source") or "") + r"\end{quote}" + "\n")
            elif bt == "formula":
                raw_eq = str(blk.get("latex") or "").split("（", 1)[0].strip()
                math_tex = (
                    raw_eq.replace("ATT", r"\mathrm{ATT}").replace("Post", r"\mathrm{Post}").replace("E[", r"\mathrm{E}[").replace("α", r"\alpha").replace("λ", r"\lambda")
                    .replace("β", r"\beta").replace("ε", r"\varepsilon")
                    .replace("−", "-").replace("×", r"\times ").replace("·", r"\cdot ")
                )
                lines.append(r"\begin{equation}" + math_tex + r"\end{equation}")
                if blk.get("text"):
                    lines.append(_tex(blk["text"]) + "\n")
            elif bt == "receipt_chart":
                fig_no += 1
                if not figure_source(blk, _receipts(er)):
                    lines.append("当前估计不可用，未绘图。")
                    continue
                lines.extend([r"\begin{figure}[htbp]\centering",
                              rf"\includegraphics[width=0.96\linewidth]{{figures/fig{fig_no}.png}}",
                              r"\caption*{\heiti\zihao{-5} "+_tex(blk.get("caption"))+"}"])
                if blk.get("note"):
                    lines.append(r"\par\raggedright\zihao{-5} "+_tex(blk["note"]))
                lines.append(r"\end{figure}")
            elif bt == "receipt_table":
                hs=blk.get("headers") or []
                if not hs:
                    continue
                n=len(hs)
                ratios={"theory_matrix":[7,14,16,22,12,29],"odd_llm":[21,19,60],
                        "theory_tests":[19,12,12,13,14,9,7,14]}.get(blk.get("table_kind"))
                if not ratios or len(ratios)!=n:
                    ratios=[1.4]+[1]*(n-1)
                spec="|"+"|".join(r">{\centering\arraybackslash}m{"+f"{.86*v/sum(ratios):.5f}"+r"\linewidth}" for v in ratios)+"|"
                def cell(v):
                    return r"\newline ".join(_tex(t) for t in str(v if v is not None else "—").splitlines())
                header=" & ".join(cell(h) for h in hs)+r" \\ \hline"
                lines.extend([r"\par\begingroup\zihao{-5}\setlength{\tabcolsep}{2pt}\renewcommand{\arraystretch}{1.18}",
                              r"\begin{longtable}{"+spec+"}",
                              r"\caption*{\heiti "+_tex(blk.get("caption"))+r"}\\",
                              r"\hline",header,r"\endfirsthead",r"\hline",header,r"\endhead"])
                for row in blk.get("rows") or []:
                    lines.append(" & ".join(cell(row[i] if i<len(row) else None) for i in range(n))+r" \\ \hline")
                lines.append(r"\end{longtable}")
                if blk.get("note"):
                    lines.append(r"\noindent "+_tex(blk["note"])+r"\par")
                lines.append(r"\endgroup")

    refs = paper.get("references") or []
    if refs:
        lines.append(r"\section*{\heiti " + ("[参考文献]" if style == "gb" else "References") + r"}")
        lines.append(r"\begin{list}{}{\setlength{\leftmargin}{2em}\setlength{\itemindent}{-2em}\setlength{\itemsep}{2pt}\small}")
        for r in refs:
            if style == "apa":
                txt = _tex(r.get("apa") or "")
            else:
                raw_g = str(r.get("gb") or "")
                j = str(r.get("journal") or "")
                if j and j in raw_g:
                    pre, post = raw_g.split(j, 1)
                    txt = _tex(pre) + r"\textit{" + _tex(j) + "}" + _tex(post)
                else:
                    txt = _tex(raw_g)
            if txt:
                lines.append(r"  \item " + txt)
        lines.append(r"\end{list}")

    lines.extend([
        "",
        r"\vfill\noindent\footnotesize 证据摘要：" + _tex(er.get("evidence") or "") + r" \quad 研究包 SHA-256：" + _tex(er.get("package") or ""),
        r"\end{document}",
        "",
    ])
    return "\n".join(lines)


def build_quarto(er: dict[str, Any]) -> str:
    paper = er.get("report") or {}
    lines = [
        "---",
        f'title: "{str(paper.get("title") or "FisherLab Report").replace(chr(34), chr(39))}"',
        f'subtitle: "{str(paper.get("subtitle") or "").replace(chr(34), chr(39))}"',
        "lang: zh-CN",
        "bibliography: references.bib",
        "format:",
        "  html: { toc: true, theme: cosmo }",
        "  typst: { toc: false }",
        "---",
        "",
        "## 摘要",
        "",
        str(paper.get("abstract") or paper.get("executive_summary") or ""),
        "",
    ]
    if paper.get("keywords"):
        lines.extend(["**关键词**：" + "；".join(str(k) for k in paper["keywords"]), ""])
    fig_no = 0
    for sec in paper.get("sections") or []:
        lines.extend([f"## {sec.get('heading') or ''}", ""])
        for blk in sec.get("blocks") or []:
            bt = blk.get("type")
            if bt == "p":
                lines.extend([str(blk.get("text") or ""), ""])
            elif bt == "list":
                lines.extend([f"- {x}" for x in blk.get("items") or []] + [""])
            elif bt == "callout":
                lines.extend([f"> **{blk.get('title') or '说明'}**：{blk.get('text') or ''}", ""])
            elif bt == "quote":
                lines.extend([f"> “{blk.get('text') or ''}” — {blk.get('source') or ''}", ""])
            elif bt == "formula":
                lines.extend(["$$", str(blk.get("latex") or ""), "$$", "", str(blk.get("text") or ""), ""])
            elif bt == "receipt_chart":
                fig_no += 1
                if figure_source(blk, _receipts(er)):
                    lines.extend([f"![{blk.get('caption', '')}](figures/fig{fig_no}.png)", "", blk.get("note") or "", ""])
            elif bt == "receipt_table":
                hs = blk.get("headers") or []
                rs = blk.get("rows") or []
                if hs:
                    lines.extend([f"**{blk.get('caption') or ''}**", "", "| " + " | ".join(str(h).replace("\n", "<br>") for h in hs) + " |", "|" + "|".join("---" for _ in hs) + "|"])
                    for r in rs:
                        lines.append("| " + " | ".join(str(c).replace("\n","<br>").replace("|", "\\|") for c in list(r)[:len(hs)]) + " |")
                    if blk.get("note"):
                        lines.extend(["", f"*{blk['note']}*"])
                    lines.append("")
    return "\n".join(lines)


def build_latex_zip(er: dict[str, Any]) -> bytes:
    """Bundle manuscript.tex, references.bib, manuscript.qmd, and compile README into a .zip."""
    buf = io.BytesIO()
    readme = (
        "FisherLab V3.4.3 · LaTeX / BibTeX / Quarto 源码包\n"
        "1. Overleaf 编译：保留 figures 文件夹及所有源文件，编译器选 XeLaTeX 即可生成中文网格表 PDF。\n"
        "2. 本机编译：xelatex manuscript.tex && xelatex manuscript.tex\n"
        "3. Quarto 编译：quarto render manuscript.qmd --to typst（需本机安装 Quarto）\n"
        "注意：全部统计表格均由 Stata 18 MP 回执确定性生成；数据为合成社会模拟，不可外推现实因果。\n"
    )
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        blocks = [b for s in er["report"]["sections"] for b in s["blocks"] if b.get("type")=="receipt_chart"]
        for i,blk in enumerate(blocks,1):
            svg=figure_source(blk,_receipts(er))
            if svg:
                z.writestr(f"figures/fig{i}.png",raster(svg)[0])
        z.writestr("manuscript.tex", build_latex(er))
        z.writestr("references.bib", build_bibtex(er))
        z.writestr("manuscript.qmd", build_quarto(er))
        z.writestr("README_COMPILE.txt", readme)
    return buf.getvalue()
