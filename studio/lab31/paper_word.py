"""Chinese top-journal OpenXML (.docx) exporter modeled strictly after 《中国行政管理》.

Exact visual parameters matched to reference manuscript:
- A4 (11906 x 16838 twips), margins top/bottom=1440, left/right=1418, footer=992.
- Pure black & white journal palette (#000000 on #FFFFFF), ZERO web-dashboard teal/cards.
- SimSun (宋体) + Times New Roman throughout; Heiti (黑体) for subtitle & bracket labels.
- Main Title 24pt (sz=48) Bold 宋体 centered; Subtitle 16pt (sz=32) Bold 黑体 centered (`——`).
- `[摘  要]` / `[关键词]` / `[数据说明]` hanging-indent inline layout (left=843, hanging=843).
- Level-1 headings (`一、问题提出`...) 11pt (sz=22) 宋体 Bold, first-line indent 2 chars.
- Body 10.5pt (sz=21) justified, first-line indent 2 chars (420 twips), superscript `[1]` citations!
- Formula: centered italic Times New Roman equation with right-aligned `(1)` tab stop.
- Fine grid tables, repeated headers and indivisible rows,
  9pt (sz=18), caption centered ABOVE, `注：…` left-aligned BELOW, `YES`/`NO`/`—` FE rows.
- Centered figure caption BELOW figure frame, `注：` beneath.
- Plain centered footer page number (`1`, `2`, `3`), NO running header clutter.
- `[参考文献]` hanging-indent bibliography with italicized English journal titles, strictly `[1]..[N]`.
"""

from __future__ import annotations

import io
import re
import zipfile
from typing import Any
from xml.sax.saxutils import escape

_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_NUMISH_RE = re.compile(r"^[\s\-+±−()\[\].,0-9eE*×%–/:<>≤≥=]+$")
_CITE_SUP_RE = re.compile(r"(\[\d{1,3}\])")


def _t(value: Any) -> str:
    return escape(_CTRL_RE.sub("", str(value if value is not None else "")))


def _rfonts(ascii_font: str = "Times New Roman", ea_font: str = "宋体") -> str:
    return (
        f'<w:rFonts w:ascii="{ascii_font}" w:hAnsi="{ascii_font}" '
        f'w:eastAsia="{ea_font}" w:cs="{ascii_font}"/>'
    )


def _equation(text):
    """Editable Office Math for the report's DID and group-time ATT expressions."""
    def token(value):
        style = "p" if value in ("Post", "ATT", "E") else "i"
        return f'<m:r><m:rPr><m:sty m:val="{style}"/></m:rPr><m:t>{escape(value)}</m:t></m:r>'
    parts = []
    for atom, group, single in re.findall(r"(ATT|Post|[^_])(?:_(?:\{([^{}]+)\}|(.)))?", text):
        base = token(atom)
        if group or single:
            base = f"<m:sSub><m:e>{base}</m:e><m:sub>{token(group or single)}</m:sub></m:sSub>"
        parts.append(base)
    return '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">' + "".join(parts) + '</m:oMath>'


def _run(
    text: str,
    *,
    size: int = 21,
    bold: bool = False,
    italic: bool = False,
    superscript: bool = False,
    color: str = "000000",
    ascii_font: str = "Times New Roman",
    ea_font: str = "宋体",
) -> str:
    rpr = [
        _rfonts(ascii_font, ea_font),
        f'<w:color w:val="{color}"/>',
        f'<w:sz w:val="{size}"/>',
        f'<w:szCs w:val="{size}"/>',
    ]
    if bold:
        rpr.append("<w:b/>")
    if italic:
        rpr.append("<w:i/>")
    if superscript:
        rpr.append('<w:vertAlign w:val="superscript"/>')
    return f'<w:r><w:rPr>{"".join(rpr)}</w:rPr><w:t xml:space="preserve">{_t(text)}</w:t></w:r>'


def _runs_with_sup_cites(text: str, *, size: int = 21, bold: bool = False, italic: bool = False, ea_font: str = "宋体") -> str:
    """Render body text with real Word superscript `[1]` citation runs."""
    parts = _CITE_SUP_RE.split(str(text or ""))
    out = []
    for p in parts:
        if not p:
            continue
        if _CITE_SUP_RE.fullmatch(p):
            out.append(_run(p, size=size, bold=False, superscript=True, ea_font=ea_font))
        else:
            out.append(_run(p, size=size, bold=bold, italic=italic, ea_font=ea_font))
    return "".join(out)


def _para(
    text: str = "",
    *,
    runs_xml: str | None = None,
    style: str | None = None,
    size: int = 21,
    bold: bool = False,
    italic: bool = False,
    color: str = "000000",
    align: str = "both",
    before: int = 0,
    after: int = 0,
    line: int = 300,
    indent_first: int = 0,
    hanging: int = 0,
    left: int = 0,
    keep_next: bool = False,
    ea_font: str = "宋体",
    tab_right: int | None = None,
    border_box: bool = False,
    sup_cites: bool = False,
) -> str:
    ppr = []
    if style:
        ppr.append(f'<w:pStyle w:val="{style}"/>')
    ppr.append(f'<w:spacing w:before="{before}" w:after="{after}" w:line="{line}" w:lineRule="auto"/>')
    if tab_right:
        ppr.append(f'<w:tabs><w:tab w:val="right" w:pos="{tab_right}"/></w:tabs>')
    if left or hanging or indent_first:
        ind = []
        if left:
            ind.append(f'w:left="{left}"')
        if hanging:
            ind.append(f'w:hanging="{hanging}"')
        if indent_first:
            ind.append(f'w:firstLine="{indent_first}"')
        ppr.append(f'<w:ind {" ".join(ind)}/>')
    if align:
        ppr.append(f'<w:jc w:val="{align}"/>')
    if keep_next:
        ppr.append("<w:keepNext/>")
    if border_box:
        ppr.append(
            '<w:pBdr>'
            '<w:top w:val="single" w:sz="4" w:space="6" w:color="444444"/>'
            '<w:left w:val="single" w:sz="4" w:space="8" w:color="444444"/>'
            '<w:bottom w:val="single" w:sz="4" w:space="6" w:color="444444"/>'
            '<w:right w:val="single" w:sz="4" w:space="8" w:color="444444"/>'
            '</w:pBdr>'
        )
    if runs_xml is None:
        runs_xml = (
            _runs_with_sup_cites(text, size=size, bold=bold, italic=italic, ea_font=ea_font)
            if sup_cites
            else _run(text, size=size, bold=bold, italic=italic, color=color, ea_font=ea_font)
        )
    return f'<w:p><w:pPr>{"".join(ppr)}</w:pPr>{runs_xml}</w:p>'


def _bib_para(item: dict[str, Any], style: str) -> str:
    """Format bibliography entry with italicized journal title (matches reference DOCX p.20-21)."""
    if style == "apa":
        txt = str(item.get("apa") or "")
        return _para(txt, size=18, align="both", after=60, line=260, left=420, hanging=420)
    txt = str(item.get("gb") or "")
    journal = str(item.get("journal") or "")
    if journal and journal in txt:
        pre, post = txt.split(journal, 1)
        rxml = _run(pre, size=18) + _run(journal, size=18, italic=True) + _run(post, size=18)
        return _para(runs_xml=rxml, size=18, align="both", after=60, line=260, left=420, hanging=420)
    return _para(txt, size=18, align="both", after=60, line=260, left=420, hanging=420)


def _journal_table(headers, rows, table_kind=""):
    """Native Word grid. A stacked estimate and its SE stay in one cell."""
    n=len(headers)
    if not n:
        return ""
    ratios={
        "theory_matrix":[7,14,16,22,12,29],
        "odd_llm":[21,19,60],
        "multi_summary":[14,12,13,13,9,9,9,12,9],
        "theory_tests":[19,12,12,13,14,9,7,14],
        "bacon_diag":[26,13,18,43],
        "desc_stats":[18,7,11,11,10,10,11,11,11],
    }.get(table_kind,[])
    if len(ratios)!=n:
        ratios=([19]+[81/(n-1)]*(n-1)) if n>1 else [100]
    widths=[round(9070*v/sum(ratios)) for v in ratios]
    widths[-1]+=9070-sum(widths)
    rule=2 if table_kind=="desc_stats" else 4
    edges="".join(f'<w:{k} w:val="single" w:sz="{rule}" w:space="0" w:color="000000"/>'
                  for k in ("top","left","bottom","right","insideH","insideV"))
    body=['<w:tbl><w:tblPr><w:tblW w:w="9070" w:type="dxa"/><w:jc w:val="center"/>',
          f'<w:tblBorders>{edges}</w:tblBorders><w:tblLayout w:type="fixed"/>',
          '<w:tblCellMar><w:top w:w="38" w:type="dxa"/><w:left w:w="42" w:type="dxa"/>'
          '<w:bottom w:w="38" w:type="dxa"/><w:right w:w="42" w:type="dxa"/></w:tblCellMar></w:tblPr>',
          '<w:tblGrid>'+''.join(f'<w:gridCol w:w="{w}"/>' for w in widths)+'</w:tblGrid>']
    for i,row in enumerate([headers,*rows]):
        repeat='<w:tblHeader/>' if i==0 else ''
        body.append(f'<w:tr><w:trPr><w:cantSplit/>{repeat}</w:trPr>')
        for j,width in enumerate(widths):
            val=row[j] if j<len(row) else None
            text="—" if val is None else f"{val:.4g}" if isinstance(val,float) else str(val)
            prose=i and ((table_kind=="theory_matrix" and j in (3,5)) or
                         (table_kind=="odd_llm" and j==2) or (table_kind=="bacon_diag" and j==3))
            runs="<w:r><w:br/></w:r>".join(_run(t,size=18) for t in text.splitlines())
            body.append(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/><w:vAlign w:val="center"/></w:tcPr>')
            body.append(_para(runs_xml=runs,align="left" if prose else "center",line=240,keep_next=i==0))
            body.append('</w:tc>')
        body.append('</w:tr>')
    return "".join(body)+"</w:tbl>"


def _illustration(blob,assets):
    from .paper_media import raster
    png,w,h=raster(blob)
    assets.append(png)
    i=len(assets)
    cx=5500000
    cy=round(cx*h/w)
    return (
        '<w:p><w:pPr><w:keepNext/><w:spacing w:before="120" w:after="0" w:line="240" w:lineRule="auto"/>'
        '<w:jc w:val="center"/></w:pPr><w:r><w:drawing>'
        '<wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{i}" name="Figure {i}"/>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{i}" name="figure{i}.png"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="rFig{i}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData>'
        '</a:graphic></wp:inline></w:drawing></w:r></w:p>'
    )


def _styles_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="宋体" w:cs="Times New Roman"/>'
        '<w:color w:val="000000"/><w:sz w:val="21"/><w:szCs w:val="21"/>'
        '</w:rPr></w:rPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>'
        '<w:pPr><w:keepNext/><w:spacing w:before="180" w:after="90"/><w:ind w:firstLine="440"/><w:outlineLvl w:val="0"/></w:pPr>'
        '<w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="宋体"/><w:b/><w:sz w:val="22"/><w:color w:val="000000"/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/>'
        '<w:pPr><w:keepNext/><w:spacing w:before="120" w:after="60"/><w:ind w:firstLine="420"/><w:outlineLvl w:val="1"/></w:pPr>'
        '<w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="宋体"/><w:b/><w:sz w:val="21"/><w:color w:val="000000"/></w:rPr></w:style>'
        '</w:styles>'
    )


def _footer_xml() -> str:
    """Plain centered page number matching 《中国行政管理》 reference footer."""
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        f'<w:r><w:rPr>{_rfonts()}<w:sz w:val="18"/></w:rPr><w:t>1</w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        '</w:p></w:ftr>'
    )


def document(er: dict[str, Any], notes: str = "", cite_style: str | None = None) -> bytes:
    """Compile frozen FisherLab expert_report into 《中国行政管理》-styled .docx."""
    out = io.BytesIO()
    paper = er.get("report") or {}
    refs_by_id = {x["receipt_id"]: x.get("data") or {} for x in (er.get("receipts") or [])}
    style = "apa" if (cite_style or paper.get("cite_style") or "gb").lower() == "apa" else "gb"

    assets = []
    parts: list[str] = []
    # Main Title: 24pt (sz=48) 宋体 Bold centered, black
    parts.append(_para(paper.get("title") or "虚拟社会实验分析报告", size=48, bold=True, align="center", before=240, after=120, line=480, ea_font="宋体"))
    # Subtitle: 16pt (sz=32) 黑体 Bold centered, black (`——...`)
    sub = str(paper.get("subtitle") or "")
    if sub:
        parts.append(_para(sub, size=32, bold=True, align="center", before=40, after=240, line=380, ea_font="黑体"))

    # Inline hanging-indent [摘  要] / [关键词] / [数据属性] (ZERO background box!)
    abstract = str(paper.get("abstract") or paper.get("executive_summary") or "")
    if abstract:
        rxml = _run("[摘  要]", size=21, bold=True, ea_font="黑体") + _run(" " + abstract, size=21, ea_font="宋体")
        parts.append(_para(runs_xml=rxml, align="both", after=60, line=280, left=843, hanging=843))
    kws = paper.get("keywords") or []
    if kws:
        rxml = _run("[关键词]", size=21, bold=True, ea_font="黑体") + _run(" " + "；".join(str(k) for k in kws), size=21, ea_font="宋体")
        parts.append(_para(runs_xml=rxml, align="left", after=60, line=280, left=843, hanging=843))
    meta_rxml = (
        _run("[数据属性]", size=21, bold=True, ea_font="黑体")
        + _run(" 虚拟社会模拟（合成数据，不可推断现实因果）   ", size=21, ea_font="宋体")
        + _run("[研究包摘要]", size=21, bold=True, ea_font="黑体")
        + _run(" " + str(er.get("package") or "—")[:16], size=21, ea_font="宋体")
    )
    parts.append(_para(runs_xml=meta_rxml, align="left", after=240, line=280, left=632, hanging=632))

    eq_no = 0
    for s in paper.get("sections") or []:
        head_txt = str(s.get("heading") or "")
        parts.append(_para(head_txt, style="Heading1", size=22, bold=True, align="left", before=200, after=90, line=300, indent_first=440, keep_next=True, ea_font="宋体"))
        for block in s.get("blocks") or []:
            bt = block.get("type")
            if bt == "p":
                parts.append(_para(str(block.get("text") or ""), size=21, align="both", line=300, indent_first=420, sup_cites=True))
            elif bt == "list":
                for item in block.get("items") or []:
                    parts.append(_para("• " + str(item), size=21, align="both", after=40, line=290, left=420, hanging=200, sup_cites=True))
            elif bt == "callout":
                ttl = str(block.get("title") or "说明")
                rxml = _run(ttl + "：", size=20, bold=True, ea_font="黑体") + _runs_with_sup_cites(str(block.get("text") or ""), size=20)
                parts.append(_para(runs_xml=rxml, align="both", before=80, after=80, line=280, indent_first=420))
            elif bt == "quote":
                parts.append(_para("“" + str(block.get("text") or "") + "”", size=20, italic=True, align="both", before=40, after=10, line=270, left=480))
                if block.get("source"):
                    parts.append(_para("——" + str(block["source"]), size=18, align="right", after=60, left=480))
            elif bt == "formula":
                eq_no += 1
                num_lbl = f"({block.get('number') or eq_no})"
                parts.append(
                    '<w:p><w:pPr><w:spacing w:before="80" w:after="80" w:line="280"/>'
                    '<w:tabs><w:tab w:val="center" w:pos="4535"/><w:tab w:val="right" w:pos="9070"/></w:tabs></w:pPr>'
                    + _run("\t", size=21)
                    + _equation(str(block.get("latex") or ""))
                    + _run("\t" + num_lbl, size=21)
                    + "</w:p>"
                )
                if block.get("text"):
                    parts.append(_para(str(block["text"]), size=21, align="both", line=300, indent_first=420, sup_cites=True))
            elif bt == "receipt_chart":
                from .paper_media import figure_source
                svg=figure_source(block,refs_by_id)
                if not svg:
                    parts.append(_para("该图缺少可核验的估计，未绘制。",size=18,align="center"))
                    continue
                parts.append(_illustration(svg,assets))
                parts.append(_para(block.get("caption") or "统计图",size=18,ea_font="黑体",align="center",
                                   before=55,after=65,line=240,keep_next=bool(block.get("note"))))
                if block.get("note"):
                    parts.append(_para(str(block["note"]),size=18,align="left",after=95,line=240))
            elif bt == "receipt_table":
                cap = str(block.get("caption") or "")
                if cap:
                    parts.append(_para(cap, size=18, bold=False, align="center", before=120, after=50, line=240, keep_next=True, ea_font="宋体"))
                headers = block.get("headers")
                rows = block.get("rows")
                if headers and rows is not None:
                    parts.append(_journal_table(list(headers), list(rows), str(block.get("table_kind") or "")))
                else:
                    data = refs_by_id.get(block.get("receipt_id"), {})
                    lrows = [x for x in (data.get("rows") or []) if not x.get("rc")]
                    keys = ["model", "term", "coef", "se", "lo", "hi", "p", "n"]
                    if data.get("section") == "stats" and lrows:
                        keys = list(lrows[0])[:8]
                    if data.get("section") == "perm":
                        keys = ["seed", "attempts", "failed", "observed", "p"]
                        lrows = [data]
                    if lrows:
                        parts.append(_journal_table(keys, [[r.get(k) for k in keys] for r in lrows], str(data.get("section") or "")))
                    else:
                        parts.append(_para("当前条件下不可估计", size=18, align="center", after=60))
                if block.get("note"):
                    parts.append(_para(str(block["note"]), size=18, align="left", before=40, after=110, line=230))

    # Bibliography matching 《中国行政管理》 `[参考文献]`
    bib = paper.get("references") or []
    if bib:
        ref_lbl = "[参考文献]" if style == "gb" else "References"
        parts.append(_para(ref_lbl, style="Heading1", size=21, bold=True, align="left", before=220, after=80, indent_first=0, keep_next=True, ea_font="黑体"))
        for item in bib:
            parts.append(_bib_para(item, style))

    # Optional researcher notes
    if notes and str(notes).strip():
        parts.append(_para("[研究者补记 · 未经统计核验]", style="Heading1", size=21, bold=True, align="left", before=200, after=80, indent_first=0, keep_next=True, ea_font="黑体"))
        for ln in str(notes).splitlines():
            parts.append(_para(ln, size=20, align="both", line=290, indent_first=420))

    sect_pr = (
        '<w:sectPr>'
        '<w:footerReference w:type="default" r:id="rIdFtr"/>'
        '<w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1418" w:bottom="1440" w:left="1418" w:header="851" w:footer="992" w:gutter="0"/>'
        '</w:sectPr>'
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<w:body>{"".join(parts)}{sect_pr}</w:body></w:document>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '<Relationship Id="rIdFtr" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>'
        '</Relationships>'
    )
    links = "".join(f'<Relationship Id="rFig{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/figure{i}.png"/>' for i in range(1,len(assets)+1))
    doc_rels=doc_rels.replace("</Relationships>",links+"</Relationships>")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for i,asset in enumerate(assets,1):
            z.writestr(f"word/media/figure{i}.png",asset)
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        z.writestr("word/styles.xml", _styles_xml())
        z.writestr("word/footer1.xml", _footer_xml())
        z.writestr("word/document.xml", doc_xml)
    return out.getvalue()
