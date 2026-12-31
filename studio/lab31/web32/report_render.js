import {eventView,eventTable,eventPlot,wireEvents} from './event_view.js'
import {mechanismFigure} from './econometrics.js'
import {summary,econTable,supplement,chart} from './econometrics.js'
// Publication-grade inline renderer & browser-only exporters (HTML / Print / Markdown / JSON)
// Statistical tables are ALWAYS pulled from verified receipt.data — never retyped by the LLM.

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const money = x => '¥' + ((Number(x) || 0) / 1e6).toFixed(4)
const fmtNum = (v, d = 4) => {
  if (v == null || v === '') return 'NA'
  const n = Number(v)
  if (!Number.isFinite(n)) return esc(v)
  return Math.abs(n) >= 1000 ? n.toLocaleString(undefined, {maximumFractionDigits: 2}) : n.toFixed(d)
}

function receiptTableData(rec) {
  if (!rec) return {head: ['项目', '数值'], rows: [['提示', '未找到对应回执']]}
  const d = rec.data || {}
  if(d.section)return econTable(d)
  if (rec.tool === 'stata_ols_cluster' && d.result) {
    const r = d.result
    const pred = r.predictor || {}
    const cons = r.intercept || {}
    const fmtRow = (name, obj) => {
      if (!obj || typeof obj !== 'object') return [name, 'NA', 'NA', 'NA']
      return [name, fmtNum(obj.coef, 4), fmtNum(obj.se, 4), obj.p == null ? 'NA' : Number(obj.p) < 0.0001 ? '<0.0001' : Number(obj.p).toFixed(4)]
    }
    // Support both Argoism result schema and direct Stata 18 fallback schema.
    const xObj = pred.coef !== undefined ? pred : (r.coefficients?.x || r.x || {})
    const cObj = cons.coef !== undefined ? cons : (r.coefficients?._cons || r.intercept || {})
    const nObs = r.n ?? r.N ?? 'NA'
    const nClust = r.n_clusters ?? r.N_clust ?? 'NA'
    return {
      head: ['变量', '系数 (Coef.)', '聚类标准误 (SE)', 'p 值'],
      rows: [
        fmtRow(d.predictor || xObj.name || 'x', xObj),
        fmtRow('常数项 (_cons)', cObj),
        ['样本量 N', String(nObs), '聚类数', String(nClust)],
        ['被解释变量', String(d.outcome || 'NA'), '聚类维度', String(d.cluster || 'NA')],
        ['执行引擎', String(d.engine || rec.engine || 'ols_cluster_v1'), '轮次筛选', d.round_filter == null ? '全期' : '第 ' + d.round_filter + ' 轮'],
      ],
    }
  }
  if (rec.tool === 'describe_panel' && d.tables) {
    return {
      head: ['数据表', '行数', '列数', '缺失字段数'],
      rows: Object.entries(d.tables).map(([name, info]) => [
        name,
        String(info.rows ?? 'NA'),
        String(info.column_count ?? 'NA'),
        String(Object.keys(info.missing_counts || {}).length),
      ]),
    }
  }
  if (rec.tool === 'mechanism_diagnostics' && d.final_round) {
    const f = d.final_round
    const rows = [
      ['主指标总体均值', fmtNum(f.all?.value, 4), '有效样本 n', String(f.all?.n ?? 'NA')],
      ['处理组均值', fmtNum(f.treatment?.value, 4), '有效样本 n', String(f.treatment?.n ?? 'NA')],
      ['对照组均值', fmtNum(f.control?.value, 4), '有效样本 n', String(f.control?.n ?? 'NA')],
      ['处理减对照差值', fmtNum(f.treatment_minus_control, 4), '对照污染人数', String(f.leak_count ?? 0)],
      ['对照污染率', f.control_contamination_rate == null ? 'NA' : (f.control_contamination_rate * 100).toFixed(1) + '%', '当轮发言人数', String(f.spoken ?? 0)],
      ['公开支持比例', f.public_support?.value == null ? 'NA' : (f.public_support.value * 100).toFixed(1) + '%', '私下支持比例', f.private_support?.value == null ? 'NA' : (f.private_support.value * 100).toFixed(1) + '%'],
      ['公开减私下差', f.public_minus_private == null ? 'NA' : (f.public_minus_private * 100).toFixed(1) + '%', '累计表达人数', String(f.ever_expressed ?? 0)],
      ['偏离中点均值（基线→期末）', fmtNum(f.distance_baseline, 2) + ' → ' + fmtNum(f.distance_final, 2), '二阶转发路径数', String(d.two_step?.path_count ?? 0)],
    ]
    for (const [k, b] of Object.entries(d.baseline_balance_smd || {})) {
      if (b.treatment_n || b.control_n) {
        rows.push(['基线平衡 ' + k + ' (SMD)', b.smd == null ? 'NA' : fmtNum(b.smd, 4), '处理/对照均数', fmtNum(b.treatment_mean, 2) + ' / ' + fmtNum(b.control_mean, 2)])
      }
    }
    return {head: ['诊断指标', '数值', '配套统计量', '数值'], rows}
  }
  if (Array.isArray(d.csv_outputs) && d.csv_outputs.length) {
    const csv = d.csv_outputs[0]
    return {head: csv.columns || [], rows: (csv.rows || []).map(r => r.map(x => String(x ?? '')))}
  }
  if (d.result_json && typeof d.result_json === 'object') {
    const entries = Object.entries(d.result_json)
    return {
      head: ['键名', '结果值'],
      rows: entries.map(([k, v]) => [k, typeof v === 'object' ? JSON.stringify(v) : String(v)]),
    }
  }
  return {head: ['字段', '内容'], rows: [['状态', rec.status || 'unknown'], ['输出摘要', String(rec.stdout || '').slice(0, 600)]]}
}

function renderThreeLineTable(rec, caption, note) {
  const {head, rows} = receiptTableData(rec)
  if(rec?.data?.section&&(!rows.length||rec.status!=='ok'))return '<p class="econ-source">'+esc(caption)+' · '+esc(rec.warnings?.join(' ')||'无可用估计')+'</p>'+supplement(rec.data)
  const capText = caption || ('回执统计表 · ' + (rec?.receipt_id || ''))
  return (
    '<figure class="report-table-wrap">' +
    '<figcaption>' + esc(capText) + (rec ? ' <button type="button" class="cite-chip" data-cite="' + esc(rec.receipt_id) + '">' + esc(rec.receipt_id) + '</button>' : '') + '</figcaption>' +
    '<div class="table"><table class="three-line-table"><thead><tr>' +
    head.map(h => '<th>' + esc(h) + '</th>').join('') +
    '</tr></thead><tbody>' +
    rows.map(r => '<tr>' + r.map(v => '<td>' + esc(v) + '</td>').join('') + '</tr>').join('') +
    '</tbody></table></div>' +
    (note ? '<small class="table-note">' + esc(note) + '</small>' : '') +
    (rec?.code_sha256 ? '<small class="table-note">代码摘要 SHA-256: ' + esc(rec.code_sha256.slice(0, 16)) + ' · 数据源快照: ' + esc((rec.argoism_snapshot_id || 'local').slice(0, 16)) + '</small>' : '') +
    '</figure>'
  )
}

// Helper: render body text with superscript [1] citations per 《中国行政管理》
const supCites = s => esc(s).replace(/\[(\d{1,3})\](?!\()/g, '<sup class="in-cite">[$1]</sup>')

// Native MathML. Parse the journal's small notation vocabulary, never raw HTML.
function renderFormulaHtml(raw) {
  const plain=String(raw??'').trim()
  const greek={alpha:'α',beta:'β',gamma:'γ',delta:'δ',epsilon:'ε',varepsilon:'ε',lambda:'λ',mu:'μ',sigma:'σ',theta:'θ',rho:'ρ',phi:'φ',chi:'χ',sum:'∑',prod:'∏',cdot:'·',times:'×',le:'≤',leq:'≤',ge:'≥',geq:'≥',ne:'≠',neq:'≠',approx:'≈',pm:'±',infty:'∞',mid:'∣'}
  const tokens=plain.replace(/\\(?:left|right)\b/g,'').match(/\\[a-zA-Z]+|ATT|Post|Cov|Var|Pr|\d+(?:\.\d+)?|[^\s]/gu)||[]
  let i=0
  function atom(depth){
    if(depth>24||i>=tokens.length)throw Error()
    let t=tokens[i++]
    if(t==='{'){
      const content=row(depth+1)
      if(tokens[i++]!=='}')throw Error()
      return '<mrow>'+content+'</mrow>'
    }
    if(t==='\\frac')return '<mfrac>'+atom(depth+1)+atom(depth+1)+'</mfrac>'
    if(t==='\\sqrt')return '<msqrt>'+atom(depth+1)+'</msqrt>'
    if(/^\\(text|mathrm|mathbb|operatorname)$/.test(t)){
      if(tokens[i++]!=='{')throw Error()
      const j=tokens.indexOf('}',i)
      if(j<0)throw Error()
      const text=tokens.slice(i,j).join('');i=j+1
      return '<mtext>'+esc(t==='\\mathbb'&&text==='E'?'𝔼':text)+'</mtext>'
    }
    if(t.startsWith('\\'))t=greek[t.slice(1)]||t.slice(1)
    if(/^\d/.test(t))return '<mn>'+esc(t)+'</mn>'
    if(/^[A-Za-zα-ωΑ-Ω]+$/.test(t))return '<mi>'+esc(t==='E'&&tokens[i]==='['?'𝔼':t)+'</mi>'
    return '<mo>'+esc(t==='-'?'−':t==='|'?'∣':t)+'</mo>'
  }
  function row(depth){
    let str=''
    while(i<tokens.length&&tokens[i]!=='}'){
      const base=atom(depth)
      let sub='',sup=''
      while(['_','^'].includes(tokens[i])){
        if(tokens[i++]==='_')sub=atom(depth+1)
        else sup=atom(depth+1)
      }
      const tag=sub&&sup?'msubsup':sub?'msub':sup?'msup':''
      str+=tag?'<'+tag+'>'+base+sub+sup+'</'+tag+'>':base
    }
    return str
  }
  try{
    const body=row(0)
    if(i!==tokens.length)throw Error()
    return '<math xmlns="http://www.w3.org/1998/Math/MathML" display="block" aria-label="'+esc(plain)+'"><mrow>'+body+'</mrow></math>'
  }catch{return esc(plain)}
}

function formatBibEntryHtml(item, style) {
  if (style === 'apa') return esc(item.apa || '')
  const txt = String(item.gb || '')
  const j = String(item.journal || '')
  if (j && txt.includes(j)) {
    const i = txt.indexOf(j)
    return esc(txt.slice(0, i)) + '<em>' + esc(j) + '</em>' + esc(txt.slice(i + j.length))
  }
  return esc(txt)
}

// Shared by the live report, standalone HTML and print.
const journalStyle = `<style>
.paper-report.paper-v2 .table table.three-line-table tr.event-mid-row td{border-top:1pt solid #222;font-weight:600;background:#f7f7f7}
.paper-report.paper-v2 .table table.three-line-table tr.event-ref-row td{background:#fbfbfb;color:#444}
.paper-report.paper-v2 .formula-row{display:grid;grid-template-columns:1fr auto;align-items:center;gap:16px;padding:12px 0;margin:8px 0;border-block:0}
.paper-report.paper-v2 .formula-eq{text-align:center;font:17.5px/1.6 "Cambria Math","STIX Two Math","Times New Roman",Georgia,serif;color:#111;padding-left:32px;letter-spacing:.01em}
.paper-report.paper-v2 .formula-no{font:14px "Times New Roman",serif;color:#222;white-space:nowrap}
.paper-report.paper-v2 .report-table-wrap,.paper-report.paper-v2 .journal-fig{margin:15px 0;max-width:100%;min-width:0;border:0;background:transparent;border-radius:0;padding:0}
.paper-report.paper-v2 .report-table-wrap .table{overflow:auto;min-width:0;background:white;border:0;border-radius:0;max-height:none;margin:0;padding:0;box-shadow:none}
.paper-report.paper-v2 .table table.three-line-table{border-collapse:collapse;table-layout:auto;width:100%;min-width:0;border:.5pt solid #555;font:9pt/1.25 "Times New Roman",SimSun,serif;font-variant-numeric:tabular-nums}
.paper-report.paper-v2 .table table.three-line-table tr :is(td,th){background:white;color:#171717;text-align:center;vertical-align:middle;white-space:pre-line;font:inherit;padding:3pt 3.5pt;min-width:0;max-width:none;position:static;border:.5pt solid #555;overflow-wrap:normal;word-break:normal}
.paper-report.paper-v2 .table table.descriptive-table tr :is(td,th){border-width:.25pt}
.paper-report.paper-v2 .table table.wide-text-table tr td:not(:first-child){text-align:left;overflow-wrap:anywhere}
.paper-report.paper-v2 .report-table-wrap figcaption,.paper-report.paper-v2 .journal-fig figcaption{position:relative;display:block;text-align:center;font:9pt/1.45 SimHei,"Microsoft YaHei",sans-serif;color:#101917;margin:5pt 0 4pt;break-after:avoid}
.paper-report.paper-v2 .report-table-wrap figcaption{padding:0 45px}
.paper-report.paper-v2 .report-table-wrap figcaption button{position:absolute;right:0;top:0;line-height:1;min-height:0;padding:2px 5px;font-size:10px}
.paper-report.paper-v2 .table-note{display:block;text-align:left;margin:4pt 0 0;color:#303532;font:9pt/1.4 "Times New Roman",SimSun,serif;break-before:avoid}
.paper-report.paper-v2 .journal-fig{break-inside:avoid;display:block}
.paper-report.paper-v2 .journal-fig .plot-scroll{overflow:auto;max-width:100%}
.paper-report.paper-v2 .journal-fig svg{display:block;width:100%;min-width:560px;height:auto;max-height:none;margin:0 auto}
@media screen{.paper-report.paper-v2 .report-table-wrap .table table{min-width:570px}}
@media print{
 .paper-report.paper-v2 .report-table-wrap{break-inside:auto}
 .paper-report.paper-v2 .report-table-wrap .table,.paper-report.paper-v2 .journal-fig .plot-scroll{overflow:visible}
 .paper-report.paper-v2 .journal-fig svg{min-width:0}
 .paper-report.paper-v2 .table table.three-line-table tr :is(td,th){padding:2pt;overflow-wrap:anywhere}
 .paper-report.paper-v2 thead{display:table-header-group}
 .paper-report.paper-v2 tr{break-inside:avoid}
 .paper-report.paper-v2 .report-table-wrap figcaption{padding:0}
}

.paper-report .event-study{display:grid;grid-template-columns:minmax(0,1fr);gap:12px;margin:20px 0;scroll-margin-top:90px;min-width:0;color:#173d3b}
.event-study .es-heading{display:flex;justify-content:space-between;align-items:center;gap:8px}
.event-study .es-heading h4{font:650 18px/1.6 "Microsoft YaHei UI",sans-serif;margin:0}
.event-study .es-test,.event-study .es-note,.event-study .es-readout{font:14px/1.75 "Microsoft YaHei",sans-serif;margin:0;text-indent:0;text-align:left}
.event-study .es-test{border-inline-start:3px solid #b57546;padding-left:12px}
.event-study .es-note{font-size:13px;color:#47635f}
.event-study .es-readout{padding:8px 12px;font-variant-numeric:tabular-nums;color:#07564e;background:#e6f4f0}
.event-study figure{min-width:0;margin:0;break-inside:avoid}
.event-study svg{display:block;width:100%;height:auto;min-width:560px}
.event-study .es-grid,.event-study .es-plot{overflow-x:auto;max-width:100%}
.event-study table{width:100%;border-collapse:collapse;border-block:1.5px solid #243c39;font:15px/1.45 Cambria,SimSun,serif;font-variant-numeric:tabular-nums}
.event-study caption,.event-study figcaption{font:bold 15px/1.65 Cambria,SimSun,serif;text-align:center;padding:7px 0;color:#132f2e}
.event-study table tr :is(th,td){text-align:center;white-space:nowrap;padding:7px 8px;border:1px solid #b5c9c5;color:#173633;background:transparent;font-size:14px}
.event-study table thead th{border-bottom:1px solid #243c39;position:static}
.event-study table .ref td{background:#f0f5f4;color:#45635c}
.event-study table .onset td{border-top:1.4px solid #916542}
.paper-report .report-formula .formula-eq math{font:normal 23px "Cambria Math","STIX Two Math",math;color:#113e3a;min-width:max-content;margin:0 auto}
.paper-report.paper-v2 .report-formula .formula-row{grid-template-columns:minmax(0,1fr) auto;gap:8px;align-items:center;padding:16px 0}
.paper-report.paper-v2 .report-formula .formula-eq{padding:4px 0;overflow-x:auto;min-width:0}
@media screen{
 .event-study:not(.interactive) .es-tools{display:none}
 .event-study .es-tools{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
 .event-study .es-tools button{color:#08675e;background:none;border:1px solid #87b9b1;border-radius:6px;padding:6px 12px;font-size:14px;min-height:32px}
 .event-study .es-tools button[aria-pressed="true"]{color:white;background:#07685e}
 .event-study .es-tools small{font:13px/1.6 "Microsoft YaHei",sans-serif;color:#486861}
 .event-study [data-period]{cursor:pointer;outline-offset:-2px}
 .event-study table tr.selected td{background:#dff1eb;color:#00594f}
 .event-study g.selected circle:last-of-type{fill:#00837526;stroke:#00796c}
 .paper-report .paper-jumps{display:flex;gap:6px 20px;flex-wrap:wrap;border-block:1px solid #c4d9d4;padding:12px 0;font:14px/1.75 "Microsoft YaHei",sans-serif}
 .paper-jumps a{color:#096659;text-decoration:none}
 .paper-jumps a:hover,.paper-jumps a:focus-visible{text-decoration:underline;text-underline-offset:4px}
 .paper-report .report-sec{scroll-margin-top:90px}
 .paper-report.paper-v2{max-width:none;background:transparent;box-shadow:none;border:0;border-radius:0;padding:0;margin:0;display:grid;grid-template-columns:minmax(0,1fr);gap:16px}
 .paper-report.paper-v2 .report-cover{text-align:left;align-items:start;border:0}
 .paper-report.paper-v2 .report-cover h2{font:700 clamp(23px,2.4vw,32px)/1.45 "Microsoft YaHei UI",sans-serif;letter-spacing:.02em;color:#0b413b;text-align:left;text-wrap:pretty}
 .paper-report.paper-v2 .report-sub{color:#44665f;font:15px/1.6 "Microsoft YaHei",sans-serif}
 .paper-report.paper-v2 .report-sec h3{font:650 20px/1.5 "Microsoft YaHei UI",sans-serif;text-indent:0;margin:22px 0 6px;color:#104a43}
 .paper-report.paper-v2 .report-sec{display:grid;grid-template-columns:minmax(0,1fr);gap:11px}
 .paper-report.paper-v2 .paper-p,.paper-report.paper-v2 .abs-hang{font:16px/1.95 Cambria,"Microsoft YaHei",sans-serif;text-align:justify;text-indent:0;padding:0;color:#253d3b;max-width:58em}
 .paper-report.paper-v2 .report-abstract{background:transparent;border:0;display:grid;gap:10px}
 .paper-report.paper-v2 .abs-meta{font-size:13px;color:#516964}
 .paper-report.paper-v2 .report-formula{padding:0;background:transparent;border:0;grid-template-columns:minmax(0,1fr)}
}
@media screen and (max-width:650px){
 .paper-report .report-formula .formula-eq math{font-size:clamp(14px,4vw,19px)}
 .paper-report.paper-v2 .report-formula .formula-row{grid-template-columns:minmax(0,1fr);gap:0}
 .paper-report .formula-no{text-align:right}
 .event-study svg{min-width:0}
 .event-study svg text{font-size:23px}
 .event-study table{table-layout:fixed}
 .event-study .es-grid table tr :is(th,td){font-size:12px;white-space:normal;overflow-wrap:anywhere;padding:6px 2px}
 .event-study .es-grid table tr>:is(:nth-child(3),:nth-child(5),:nth-child(8)){display:none}
 .event-study .es-grid table tr>:nth-child(1){width:14%}
 .event-study .es-grid table tr>:nth-child(2){width:11%}
 .event-study .es-grid table tr>:nth-child(4){width:21%}
 .event-study .es-grid table tr>:nth-child(6){width:35%}
 .event-study .es-grid table tr>:nth-child(7){width:19%}
 .event-study .es-grid table tr td:nth-child(6){word-break:keep-all}
 .event-study .es-readout{font-size:12px}
 .paper-report .paper-jumps{gap:5px 12px}
 .event-study .es-grid tr>:first-child{position:sticky;left:0;background:white}
 .event-study .es-grid tr.selected>:first-child{background:#dff1eb}
 .paper-report.paper-v2 .paper-p,.paper-report.paper-v2 .abs-hang{font-size:15px}
}
@media print{
 .event-study svg{min-width:0}
 .event-study .es-grid,.event-study .es-plot{overflow:visible}
 .event-study table tr :is(th,td){padding:3px;font-size:10pt}
 .event-study .no-print,.paper-jumps{display:none}
 .paper-report .report-formula .formula-eq math{color:#111;font-size:15pt}
}
</style>`

function journalSVG(source) {
  if (!source || !String(source).trim().startsWith('<svg')) return ''
  const xml = new DOMParser().parseFromString(source,'image/svg+xml')
  const root = xml.documentElement
  if (root.localName!=='svg' || root.namespaceURI!=='http://www.w3.org/2000/svg') return ''
  const tags = new Set(['svg','text','circle','line','rect','path'])
  const attrs = new Set('xmlns role aria-label viewBox x y x1 x2 y1 y2 width height cx cy r d fill stroke stroke-width stroke-dasharray text-anchor font-family font-size font-weight'.split(' '))
  for (const el of xml.querySelectorAll('*')) {
    if (!tags.has(el.tagName) || el.namespaceURI!==root.namespaceURI) return ''
    for (const a of el.attributes) {
      if (!attrs.has(a.name)) return ''
      if (['fill','stroke'].includes(a.name) && !/^(?:#[0-9a-f]{3,8}|[a-z]+)$/i.test(a.value)) return ''
    }
  }
  return new XMLSerializer().serializeToString(root)
}

function renderPreformattedThreeLine(blk, rec) {
  const head = blk.headers || []
  const rows = blk.rows || []
  const capText = blk.caption || ('统计表 · ' + (rec?.receipt_id || ''))
  const wide = ['theory_matrix', 'odd_llm'].includes(blk.table_kind)
  const cls = 'three-line-table' + (blk.table_kind==='desc_stats' ? ' descriptive-table' : '') + (wide ? ' wide-text-table' : '') + (blk.table_kind === 'multi_model' ? ' multi-model-table' : '')
  return (
    '<figure class="report-table-wrap">' +
    '<figcaption>' + esc(capText) + (rec ? ' <button type="button" class="cite-chip no-print" data-cite="' + esc(rec.receipt_id) + '">' + esc(rec.receipt_id) + '</button>' : '') + '</figcaption>' +
    '<div class="table"><table class="' + cls + '"><thead><tr>' +
    head.map(h => '<th>' + esc(h) + '</th>').join('') +
    '</tr></thead><tbody>' +
    rows.map((r) => {
      const splitRow = blk.table_kind === 'multi_model' && (r[0] === 'Individual FE' || r[0] === '个体固定效应')
      const evJoint = blk.table_kind === 'event_study' && r[0] === '联合检验'
      const evRef = blk.table_kind === 'event_study' && String(r[0] || '').startsWith('基准期')
      const rCls = splitRow ? 'mid-rule-row' : evJoint ? 'event-mid-row' : evRef ? 'event-ref-row' : ''
      return '<tr' + (rCls ? ' class="' + rCls + '"' : '') + '>' + head.map((_, ci) => '<td>' + esc(r[ci] ?? '—') + '</td>').join('') + '</tr>'
    }).join('') +
    '</tbody></table></div>' +
    (blk.note ? '<small class="table-note">' + esc(blk.note) + '</small>' : '') +
    '</figure>'
  )
}

function renderScorecardHtml(sc) {
  if (!sc || !Array.isArray(sc.dimensions) || !sc.dimensions.length) return ''
  const srcLbl = sc.source === 'llm_reviewer' ? 'AI 同行评议自检' : '确定性五维审稿量规'
  const items = sc.dimensions.map(d =>
    '<div class="rubric-row"><div class="rubric-head"><b>' + esc(d.name) + '</b><span>' + esc(d.score) + ' / 5</span></div>' +
    '<div class="rubric-bar"><i style="width:' + Math.max(0, Math.min(100, (Number(d.score) || 0) * 20)) + '%"></i></div>' +
    '<small>' + esc(d.note || '') + '</small></div>'
  ).join('')
  return '<section class="report-sec rubric-card"><h3>审稿质量自检量规 · ' + esc(srcLbl) + '（综合 ' + esc(sc.overall) + ' / 5.0）</h3><div class="rubric-grid">' + items + '</div><small class="table-note">量规参考《经济研究》《社会学研究》与 ASR 审稿维度，仅作内部质控参考，不等同人工同行评审结论。</small></section>'
}

function renderBibliographyHtml(bib, style) {
  if (!Array.isArray(bib) || !bib.length) return ''
  const title = style === 'apa' ? 'References' : '[参考文献]'
  return '<section class="report-sec bib-sec" id="er-sec-refs"><h3 class="bib-heading">' + title + '</h3><div class="bib-list">' +
    bib.map(x => '<p class="bib-entry">' + formatBibEntryHtml(x, style) + '</p>').join('') +
    '</div></section>'
}

function chipsHtml(list) {
  if (!Array.isArray(list) || !list.length) return ''
  return '<span class="cite-group">' + list.map(id => '<button type="button" class="cite-chip" data-cite="' + esc(id) + '">' + esc(id) + '</button>').join('') + '</span>'
}

export function renderExpertReportHtml(er) {
  const rep = er.report || {}
  const ver = er.verification || {}
  const usage = er.usage_summary || {}
  const receipts = er.receipts || []
  const byId = Object.fromEntries(receipts.map(r => [r.receipt_id, r]))
  const man = er.argoism_manifest || {}
  const secs = rep.sections || []
  const strengthLabel = {low:'探索性 · 证据较弱',moderate:'中等参考',exploratory:'虚拟机制探索'}[rep.evidence_strength] || '虚拟机制探索'
  const engineLabel = er.expert_mode === 'local_only' ? '本机确定性报告' : (er.provider + ' / ' + er.model + (er.thinking_effort === 'max' ? ' · 最高档思考' : ''))
  const badgeVer = ver.passed
    ? '<span class="report-badge ok">引用已核对 · 数值见回执</span>'
    : '<span class="report-badge warn">含待核对项（' + (ver.issues?.length || 0) + '）</span>'
  const argoBadge = man.argoism_connected
    ? '<span class="report-badge">隔离 Argoism · ' + esc(String(man.snapshot_id).slice(0, 8)) + '</span>'
    : '<span class="report-badge">本地沙箱</span>'
  const costBadge = er.expert_mode === 'local_only'
    ? '<span class="report-badge">零云端费用</span>'
    : '<span class="report-badge">估算 ' + money(usage.used_micro_cny) + ' / ' + money(usage.max_cost_micro_cny) + '</span>'

  const warnBox = (!ver.passed || (man.warnings || []).length)
    ? '<div class="report-callout warn"><strong>核对与环境说明</strong>' +
      (ver.issues || []).map(i => '<p>• ' + esc(i) + '</p>').join('') +
      (man.warnings || []).map(i => '<p>• ' + esc(i) + '</p>').join('') +
      '</div>'
    : ''

  const kpis = (rep.key_findings || []).length
    ? '<div class="report-kpi">' + rep.key_findings.map(k =>
        '<div><small>' + esc(k.label) + ' ' + chipsHtml(k.citations) + '</small><strong>' + esc(k.value) + '</strong><small>' + esc(k.detail || '') + '</small></div>'
      ).join('') + '</div>'
    : ''

  const toc = secs.length
    ? '<div class="report-toc" role="navigation" aria-label="报告目录"><small>目录</small>' +
      secs.map((s, idx) => '<a href="#er-sec-' + idx + '">' + esc(s.heading || ('章节 ' + (idx + 1))) + '</a>').join('') +
      '</div>'
    : ''

  const profile=receipts.find(a=>a.data?.profile)?.data.profile||{}
  const printed=new Set()
  const body = secs.map((s, idx) => {
    const blocks = (s.blocks || []).map(blk => {
      const rec=byId[blk.receipt_id]
      if(['receipt_chart','receipt_table'].includes(blk.type)&&rec?.data?.section==='event'){
        if(printed.has(rec))return ''
        const view=eventView(rec,profile)
        if(view){printed.add(rec);return view}
      }
      if(blk.type==='p'&&/^为刻画冲击前后的动态响应路径并检验平行趋势假设，表 2b/.test(blk.text)&&receipts.some(r=>r.data?.section==='event'&&eventTable(r.data,profile).pts.length))return ''
      if (blk.type === 'p') return '<p class="paper-p">' + supCites(blk.text) + '</p>'
      if (blk.type === 'list') return '<ul class="report-list">' + (blk.items || []).map(i => '<li>' + supCites(i) + '</li>').join('') + '</ul>'
      if (blk.type === 'callout') {
        const tone = ['warn', 'key', 'info'].includes(blk.tone) ? blk.tone : 'info'
        return '<div class="report-callout ' + tone + '">' + (blk.title ? '<strong>' + esc(blk.title) + '：</strong>' : '') + '<span>' + supCites(blk.text) + '</span></div>'
      }
      if (blk.type === 'quote') {
        return '<blockquote class="report-quote"><p>“' + esc(blk.text) + '”</p>' + (blk.source ? '<cite>—— ' + esc(blk.source) + '</cite>' : '') + '</blockquote>'
      }
      if (blk.type === 'formula') {
        return '<div class="report-formula"><div class="formula-row"><div class="formula-eq">' + renderFormulaHtml(blk.latex || '') + '</div>' + (blk.number ? '<span class="formula-no">（' + esc(blk.number) + '）</span>' : '') + '</div>' + (blk.text ? '<p class="paper-p">' + supCites(blk.text) + '</p>' : '') + '</div>'
      }
      if(blk.type==='receipt_chart'){
        const svg = journalSVG(blk.svg)
        if (svg) {
          return '<figure class="econ-fig journal-fig" data-cite="'+esc(blk.receipt_id)+'" tabindex="0"><div class="plot-scroll">'+svg+'</div><figcaption class="fig-cap-below">'+esc(blk.caption||'统计图')+'</figcaption>'+(blk.note?'<small class="table-note">'+esc(blk.note)+'</small>':'')+'</figure>'
        }
        const fig=chart(byId[blk.receipt_id]?.data,byId.R4?.data?.profile)
        return fig?'<div class="journal-fig-wrap" data-cite="'+esc(blk.receipt_id)+'" tabindex="0">'+fig+'<div class="fig-cap-below">'+esc(blk.caption||'')+'</div></div>':''
      }
      if (blk.type === 'receipt_table') {
        if (Array.isArray(blk.headers) && blk.headers.length && Array.isArray(blk.rows)) {
          return renderPreformattedThreeLine(blk, byId[blk.receipt_id])
        }
        return renderThreeLineTable(byId[blk.receipt_id], blk.caption, blk.note)+(byId[blk.receipt_id]?.status==="ok"?supplement(byId[blk.receipt_id].data):"")
      }
      return ''
    }).join('')
    return '<section class="report-sec" id="er-sec-' + idx + '"><h3>' + esc(s.heading) + ' <span class="no-print">' + chipsHtml(s.citations) + '</span></h3>' + blocks + '</section>'
  }).join('')

  const split = (
    '<div class="report-split">' +
    '<div class="report-callout info"><strong>竞争解释与研究局限</strong><ul class="report-list">' +
    (rep.limitations || []).map(i => '<li>' + esc(i) + '</li>').join('') +
    '</ul></div>' +
    '<div class="report-callout key"><strong>后续实验与稳健性建议</strong><ul class="report-list">' +
    (rep.next_experiments || []).map(i => '<li>' + esc(i) + '</li>').join('') +
    '</ul></div></div>'
  )

  const appendixRows = receipts.map(r =>
    '<tr><td><button type="button" class="cite-chip" data-cite="' + esc(r.receipt_id) + '">' + esc(r.receipt_id) + '</button></td>' +
    '<td>' + esc(r.tool) + '</td><td>' + esc(r.status) + '</td>' +
    '<td>' + esc(r.purpose) + '</td><td>' + esc(r.code_sha256 ? r.code_sha256.slice(0, 12) : '—') + '</td>' +
    '<td>' + (r.elapsed_ms || 0) + ' ms</td></tr>'
  ).join('')
  const appendix = (
    '<details class="definition report-appendix"><summary>可复现附录 · Argoism / Stata / Python 回执清单（' + receipts.length + ' 项）</summary>' +
    '<p class="muted">证据摘要：' + esc(er.evidence) + ' · 数据包 SHA-256：' + esc(man.bundle_digest ? man.bundle_digest.slice(0, 20) : '—') + ' · 正式 Argoism 写入：否</p>' +
    '<div class="table"><table class="three-line-table"><thead><tr><th>编号</th><th>工具</th><th>状态</th><th>目的</th><th>代码摘要</th><th>耗时</th></tr></thead><tbody>' +
    appendixRows + '</tbody></table></div></details>'
  )

  const isV2 = rep.schema_version === 'fl-paper-2'
  const citeStyle = rep.cite_style || er.cite_style || 'gb'
  const absBlock = rep.abstract
    ? '<div class="report-abstract">' +
      '<p class="abs-hang"><b>[摘&nbsp;&nbsp;要]</b> ' + supCites(rep.abstract) + '</p>' +
      ((rep.keywords || []).length ? '<p class="abs-hang"><b>[关键词]</b> ' + esc(rep.keywords.join('；')) + '</p>' : '') +
      '<p class="abs-hang abs-meta"><b>[数据属性]</b> 虚拟社会模拟（合成数据，不可推断现实因果）&emsp;<b>[引用体例]</b> ' + (citeStyle === 'apa' ? 'APA 7th' : 'GB/T 7714-2015') + '&emsp;<b>[研究包]</b> ' + esc(String(er.package || '—').slice(0, 12)) + '</p>' +
      '</div>'
    : '<div class="report-callout key"><strong>执行摘要</strong><p>' + esc(rep.executive_summary || '') + '</p></div>'
  const metaBar = isV2
    ? '<div class="paper-audit-bar no-print">' +
      '<span class="report-badge">' + esc(engineLabel) + '</span>' +
      badgeVer + argoBadge + costBadge +
      '</div>'
    : ''
  return (
    '<article class="paper-report' + (isV2 ? ' paper-v2' : '') + '" data-expert-report>' +
    journalStyle + metaBar +
    '<div class="report-cover">' +
    (isV2 ? '' : '<small>FisherLab 深度分析报告 · 合成社会模拟（不能推断现实因果）</small>') +
    '<h2>' + esc(rep.title || '深度分析报告') + '</h2>' +
    (rep.subtitle ? '<p class="report-sub">' + esc(rep.subtitle) + '</p>' : '') +
    (isV2 ? '' : '<div class="report-badges"><span class="report-badge primary">' + esc(engineLabel) + '</span><span class="report-badge">' + esc(strengthLabel) + '</span>' + badgeVer + argoBadge + costBadge + '</div>') +
    '</div>' +
    (isV2 ? '' : summary(byId.R4?.data?.profile)) + (isV2 && ver.passed && !(man.warnings || []).length ? '' : warnBox) +
    absBlock +
    (isV2 ? '' : kpis) + (isV2 ? '<div role="navigation" class="paper-jumps no-print" aria-label="报告章节">'+secs.map((a,i)=>'<a href="#er-sec-'+i+'">'+esc(a.heading)+'</a>').join('')+(printed.size?'<a href="#er-event">事件研究 ↗</a>':'')+'</div>' : toc) + body +
    renderBibliographyHtml(rep.references, citeStyle) +
    (isV2 ? '<div class="no-print">' + renderScorecardHtml(rep.review_scorecard) + '</div>' : split) +
    (er.notes?'<section class="report-sec"><h3>[研究者补记 · 未经统计核验]</h3><p class="paper-p" style="white-space:pre-wrap">'+esc(er.notes)+'</p></section>':'')+
    '<div class="no-print">' + appendix + '</div>' +
    '</article>'
  )
}

export function wireReceiptInspector(root, er, modal) {
  wireEvents(root)
  const byId = Object.fromEntries((er.receipts || []).map(r => [r.receipt_id, r]))
  root.querySelectorAll('[data-cite]').forEach(el => {
    el.onkeydown=e=>{if(e.key==='Enter'&&el.tagName!=='BUTTON')el.click()}
    el.onclick = ev => {
      ev.stopPropagation()
      const rec = byId[el.dataset.cite]
      if (!rec) return modal('未找到回执', '<p>未找到编号 ' + esc(el.dataset.cite) + ' 对应的本地回执。</p>')
      const codePart = rec.code_preview ? '<details open><summary>代码预览（SHA-256: ' + esc((rec.code_sha256 || '').slice(0, 16)) + '）</summary><pre class="receipt-code">' + esc(rec.code_preview) + '</pre></details>' : ''
      const outPart = rec.stdout ? '<details open><summary>输出日志' + (rec.truncated ? '（已截断）' : '') + '</summary><pre class="receipt-code">' + esc(rec.stdout) + '</pre></details>' : ''
      const warnPart = (rec.warnings || []).length ? '<div class="report-callout warn"><strong>提示</strong>' + rec.warnings.map(w => '<p>' + esc(w) + '</p>').join('') + '</div>' : ''
      modal(
        '回执详情 · ' + rec.receipt_id + '（' + rec.tool + '）',
        '<div class="stack">' +
        '<p class="muted">状态：<b>' + esc(rec.status) + '</b> · 耗时 ' + (rec.elapsed_ms || 0) + ' ms · 快照 ' + esc(rec.argoism_snapshot_id || 'local') + (rec.run_id ? ' · Run ' + esc(rec.run_id) : '') + '</p>' +
        '<p>目的：' + esc(rec.purpose) + '</p>' +
        '<small>输入哈希：' + esc((rec.input_hash || '').slice(0, 32)) + '</small>' +
        warnPart + (rec.data?.section?'<pre class="receipt-code">'+esc(JSON.stringify(rec.data,null,2))+'</pre><small>完整脚本与日志见研究包</small>':'')+ codePart + outPart +
        '</div>'
      )
    }
  })
}

export function buildMarkdown(er) {
  const rep = er.report || {}
  const man = er.argoism_manifest || {}
  const ver = er.verification || {}
  const byId = Object.fromEntries((er.receipts || []).map(r => [r.receipt_id, r]))
  const lines = [
    '# ' + (rep.title || '深度分析报告'),
    '',
    '> ' + (rep.subtitle || '合成社会模拟，不能推断现实因果。'),
    '> 模型：' + (er.expert_mode === 'local_only' ? '本机确定性报告' : er.provider + ' / ' + er.model + (er.thinking_effort === 'max' ? '（最高档思考）' : '')) + ' · 核对：' + (ver.passed ? '通过' : '含待核对项') + ' · Argoism 快照：' + (man.snapshot_id || '无'),
    '',
    '## 执行摘要',
    '',
    rep.executive_summary || '',
    '',
  ]
  if ((rep.key_findings || []).length) {
    lines.push('| 指标 | 数值 | 说明 | 回执 |', '|---|---|---|---|')
    for (const k of rep.key_findings) {
      lines.push('| ' + [k.label, k.value, k.detail || '', (k.citations || []).join(', ')].map(x => String(x).replaceAll('|', '\\|')).join(' | ') + ' |')
    }
    lines.push('')
  }
  if(er.notes)lines.push('## 研究者补记 · 未经统计核验','',er.notes,'')
  if(er.package)lines.push('研究包 SHA-256 '+er.package,'','指标与版本 '+JSON.stringify(byId.R4.data.profile),'')
  for (const s of rep.sections || []) {
    lines.push('## ' + s.heading + ((s.citations || []).length ? ' [' + s.citations.join(', ') + ']' : ''), '')
    for (const blk of s.blocks || []) {
      if (blk.type === 'p') lines.push(blk.text, '')
      else if (blk.type === 'list') lines.push(...(blk.items || []).map(i => '- ' + i), '')
      else if (blk.type === 'callout') lines.push('> **' + (blk.title || '说明') + '**：' + blk.text, '')
      else if (blk.type === 'quote') lines.push('> “' + blk.text + '” — ' + (blk.source || ''), '')
      else if (blk.type === 'formula') lines.push('$$', blk.latex || '', '$$', '', blk.text || '', '')
      else if(['receipt_chart','receipt_table'].includes(blk.type)&&byId[blk.receipt_id]?.data?.section==='event'){
        const rec=byId[blk.receipt_id]
        const {head,rows,pts}=eventTable(rec.data,byId.R4?.data?.profile)
        if(blk.type==='receipt_chart')lines.push(eventPlot(pts),'')
        else lines.push('| '+head.join(' | ')+' |','|'+head.map(()=>'---').join('|')+'|',...rows.map(r=>'| '+r.join(' | ')+' |'),'',supplement(rec.data),'')
      }
      else if(blk.type==='receipt_chart')lines.push(journalSVG(blk.svg) || ('见研究包 '+blk.receipt_id),'','**'+(blk.caption||'图表')+'**',blk.note||'','')
      else if (blk.type === 'receipt_table') {
        if (Array.isArray(blk.headers) && blk.headers.length && Array.isArray(blk.rows)) {
          lines.push('**' + (blk.caption || blk.receipt_id) + '**', '')
          lines.push('| ' + blk.headers.map(v=>esc(v).replaceAll('\n','<br>').replaceAll('|','&#124;')).join(' | ') + ' |', '|' + blk.headers.map(() => '---').join('|') + '|')
          for (const r of blk.rows) lines.push('| ' + blk.headers.map((_, ci) => esc(r[ci] ?? '—').replaceAll('\n','<br>').replaceAll('|', '\\|')).join(' | ') + ' |')
          if (blk.note) lines.push('', '*' + blk.note + '*')
          lines.push('')
          continue
        }
        const rec = byId[blk.receipt_id]
        if(rec?.data?.section)lines.push(supplement(rec.data).replace(/<[^>]+>/g,' '),'')
        if(rec?.status==='unavailable'){lines.push(rec.warnings.join(' '),'');continue}
        const {head, rows} = receiptTableData(rec)
        lines.push('**' + (blk.caption || blk.receipt_id) + '**', '')
        lines.push('| ' + head.join(' | ') + ' |', '|' + head.map(() => '---').join('|') + '|')
        for (const r of rows) lines.push('| ' + r.map(x => String(x).replaceAll('|', '\\|')).join(' | ') + ' |')
        if (blk.note) lines.push('', '*' + blk.note + '*')
        lines.push('')
      }
    }
  }
  if (Array.isArray(rep.references) && rep.references.length) {
    const cs = rep.cite_style || er.cite_style || 'gb'
    lines.push('## ' + (cs === 'apa' ? 'References (APA 7th)' : '参考文献（GB/T 7714-2015）'), '', ...rep.references.map(x => '- ' + (cs === 'apa' ? x.apa : x.gb)), '')
  }
  lines.push('## 竞争解释与局限', '', ...(rep.limitations || []).map(i => '- ' + i), '')
  lines.push('## 后续实验建议', '', ...(rep.next_experiments || []).map(i => '- ' + i), '')
  lines.push('## 可复现附录', '', '| 编号 | 工具 | 状态 | 目的 | 代码摘要 |', '|---|---|---|---|---|')
  for (const r of er.receipts || []) {
    lines.push('| ' + [r.receipt_id, r.tool, r.status, r.purpose, r.code_sha256 ? r.code_sha256.slice(0, 12) : '—'].map(x => String(x).replaceAll('|', '\\|')).join(' | ') + ' |')
  }
  return lines.join('\n')
}

export function buildStandaloneHtml(er) {
  const title = esc(er.report?.title || 'FisherLab 深度分析报告')
  const inner = renderExpertReportHtml(er)
  const css = `
.paper-report,.paper-report>* , .report-sec,.report-table-wrap{min-width:0;max-width:100%;overflow-wrap:anywhere}
.paper-report .table{overflow-x:auto}
.econ-head,.econ-est{display:flex;align-items:baseline;justify-content:space-between;gap:12px;flex-wrap:wrap}
.econ-head{color:#17443d;padding-top:10px;font-size:15px}
.econ-est{padding:14px 0;border-block:1px solid #b8cdc8;color:#30534c;font-variant-numeric:tabular-nums}
.econ-est b{font:600 28px Georgia,serif;color:#005d53}
.econ-source,.econ-fig small{font-size:12px;color:#47645e;line-height:1.7}
.econ-fig{margin:12px 0;padding:16px 0;border-block:1px solid #b8cdc8;break-inside:avoid;overflow-x:auto}
.econ-fig figcaption{font-weight:600;color:#164d44}
.econ-fig svg{display:block;width:100%;min-width:475px;font:14px system-ui;fill:#274c45}
.paper-report .three-line-table td,.paper-report .three-line-table th{white-space:nowrap;font-size:12px;text-align:right;padding:7px 6px;font-variant-numeric:tabular-nums}
.paper-report .three-line-table :is(td,th):first-child{text-align:left}
.paper-report .wide-text-table td,.paper-report .wide-text-table th{white-space:normal;text-align:left;vertical-align:top;line-height:1.5}
.paper-report .multi-model-table td,.paper-report .multi-model-table th{text-align:center}
.paper-report .multi-model-table :is(td,th):first-child{text-align:left}
.paper-report .mid-rule-row td{border-top:1px solid #99b2ad}
.report-abstract{padding:16px 20px;border-radius:10px;background:#f4faf8;border-block:1px solid #cde0db;display:grid;gap:8px}
.report-abstract strong{text-align:center;color:#0b4d45;letter-spacing:.2em}
.report-abstract p{margin:0;text-align:justify;text-indent:2em;font-size:14px}
.report-keywords{text-indent:0 !important;font-size:13px;color:#1a3a35}
.report-formula{padding:10px 16px;background:#f7fafa;border-radius:8px;display:grid;gap:6px}
.formula-eq{text-align:center;font:italic 15px Georgia,"Times New Roman",serif;color:#103832}
.rubric-card{background:#f8fbfa;border:1px solid #d9e7e4;border-radius:10px;padding:14px 16px}
.rubric-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px}
.rubric-row{background:#fff;border:1px solid #e2ecea;border-radius:8px;padding:10px 12px;display:grid;gap:4px}
.rubric-head{display:flex;justify-content:space-between;font-size:13px;color:#123b35}
.rubric-bar{height:6px;border-radius:999px;background:#e5efec;overflow:hidden}
.rubric-bar i{display:block;height:100%;background:#0a6b5f}
.bib-list{display:grid;gap:6px}
.bib-entry{margin:0;padding-left:2em;text-indent:-2em;font-size:13px;line-height:1.65;color:#223532}
@media print{.paper-report .report-table-wrap{break-inside:auto}.paper-report tr,.econ-fig{break-inside:avoid}.paper-report .table{overflow:visible}.paper-report .three-line-table :is(th,td){white-space:normal;overflow-wrap:anywhere;font-size:7.5pt;padding:4px 2px}.paper-report .three-line-table{width:100%;min-width:0}.paper-report .report-sec{break-inside:auto}.econ-fig svg{min-width:0}}

*{box-sizing:border-box}body{margin:0;padding:32px;background:#f4f7f6;color:#172723;font:15px/1.75 "Segoe UI","Microsoft YaHei UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
.paper-report{max-width:860px;margin:0 auto;background:#fff;padding:42px 48px;border:1px solid #dbe7e5;border-radius:14px;display:grid;gap:18px}
.report-cover{border-bottom:2px solid #08796c;padding-bottom:18px;display:grid;gap:8px}
/* === 《中国行政管理》 monochrome print/journal overrides for paper-v2 === */
.paper-report.paper-v2{max-width:820px;background:#fff;border:1px solid #d4d4d4;border-radius:4px;padding:48px 54px;color:#000;font:14px/1.65 "Times New Roman","SimSun","宋体",serif;gap:10px}
.paper-v2 .paper-audit-bar{display:flex;flex-wrap:wrap;gap:6px;padding-bottom:10px;border-bottom:1px dashed #d0d0d0;margin-bottom:6px;font-family:"Microsoft YaHei UI",sans-serif}
.paper-v2 .report-badge{background:#f5f5f5;color:#222;border:1px solid #ccc;font-size:11px;border-radius:3px}
.paper-v2 .report-cover{border-bottom:0;padding-bottom:8px;text-align:center;gap:6px}
.paper-v2 .report-cover h2{font:700 26px/1.4 "SimSun","宋体","Songti SC",serif;color:#000;text-wrap:balance;margin:6px 0 4px}
.paper-v2 .report-sub{font:700 17px/1.4 "SimHei","黑体","Microsoft YaHei",sans-serif;color:#000;margin:0 0 12px}
.paper-v2 .report-abstract{background:none;border:0;padding:4px 0 10px;gap:4px}
.paper-v2 .abs-hang{margin:0;padding-left:4.5em;text-indent:-4.5em;text-align:justify;font:13.5px/1.6 "Times New Roman","SimSun","宋体",serif;color:#000}
.paper-v2 .abs-hang b{font-family:"SimHei","黑体","Microsoft YaHei",sans-serif;font-weight:700}
.paper-v2 .abs-meta{padding-left:0;text-indent:0;margin-top:4px;margin-bottom:10px}
.paper-v2 .report-sec{margin-top:6px;gap:6px}
.paper-v2 .report-sec h3{font:700 15px/1.5 "SimSun","宋体",serif;color:#000;border-left:0;padding-left:0;text-indent:2em;margin:12px 0 4px}
.paper-v2 .report-sec h3.bib-heading{font-family:"SimHei","黑体","Microsoft YaHei",sans-serif;text-indent:0;margin-top:18px}
.paper-v2 .paper-p{margin:0;text-align:justify;text-indent:2em;font:14px/1.65 "Times New Roman","SimSun","宋体",serif;color:#000}
.paper-v2 .in-cite{font-size:10px;line-height:0;vertical-align:super;color:#000}
.paper-v2 .report-list{color:#000;font:13.5px/1.6 "Times New Roman","SimSun","宋体",serif;padding-left:2.4em}
.paper-v2 .report-callout{background:none;border:0;padding:2px 0;text-indent:2em;color:#000;font:13.5px/1.6 "Times New Roman","SimSun","宋体",serif;display:block}
.paper-v2 .report-quote{background:none;border-left:2px solid #666;color:#222;margin:4px 24px}
.paper-v2 .report-formula{background:none;border:0;padding:4px 0}
.paper-v2 .formula-row{display:grid;grid-template-columns:1fr auto;align-items:center;gap:16px;padding:12px 0;margin:8px 0}
.paper-v2 .formula-eq{text-align:center;font:17.5px/1.6 "Cambria Math","STIX Two Math","Times New Roman",Georgia,serif;color:#111;padding-left:32px;letter-spacing:.01em}
.paper-v2 .formula-no{font:14px "Times New Roman",serif;color:#222;white-space:nowrap}
.paper-v2 .report-table-wrap{margin:10px 0}
.paper-v2 .report-table-wrap figcaption{justify-content:center;font:700 13px/1.4 "Times New Roman","SimSun","宋体",serif;color:#000;margin-bottom:4px}
.paper-v2 .three-line-table{border-top:1.5pt solid #000;border-bottom:1.5pt solid #000;font:12px/1.35 "Times New Roman","SimSun","宋体",serif;color:#000}
.paper-v2 .three-line-table thead th{background:#fff;border-bottom:0.75pt solid #000;color:#000;font-weight:700;text-align:center;padding:6px 5px}
.paper-v2 .three-line-table td{border-bottom:0;color:#000;padding:5px 5px;text-align:center}
.paper-v2 .three-line-table :is(td,th):first-child{text-align:left}
.paper-v2 .wide-text-table th,.paper-v2 .wide-text-table td{white-space:normal;text-align:left;vertical-align:top;min-width:64px}
.paper-v2 .wide-text-table :is(th,td):first-child{white-space:nowrap;min-width:36px;text-align:center}
.paper-v2 .mid-rule-row td{border-top:0.5pt solid #666}
.paper-v2 .table-note{color:#000;font:11.5px/1.5 "Times New Roman","SimSun","宋体",serif;margin-top:4px}
.paper-v2 .journal-fig,.paper-v2 .journal-fig-wrap .econ-fig{border:0;padding:8px 0 2px;margin:8px 0;text-align:center}
.paper-v2 .journal-fig-wrap .econ-fig figcaption{display:none}
.paper-v2 .journal-fig-wrap .econ-fig svg{filter:grayscale(100%) contrast(1.15)}
.paper-v2 .fig-cap-below{text-align:center;font:12.5px/1.5 "Times New Roman","SimSun","宋体",serif;color:#000;margin-top:4px}
.paper-v2 .bib-list{gap:4px}
.paper-v2 .bib-entry{font:12.5px/1.55 "Times New Roman","SimSun","宋体",serif;color:#000;padding-left:2.2em;text-indent:-2.2em;margin:0}
.paper-v2 .bib-entry em{font-style:italic}
.paper-v2 .rubric-card{margin-top:16px;background:#fafafa;border:1px solid #d5d5d5;border-radius:4px;font-family:"Microsoft YaHei UI",sans-serif}
.paper-v2 .rubric-bar i{background:#333}
.paper-v2 .cite-chip{background:#f2f2f2;color:#333;border:1px solid #ccc;font-family:"Microsoft YaHei UI",sans-serif}
@media print{.no-print{display:none!important}body{background:#fff;padding:0}.paper-report.paper-v2{border:0;padding:0;max-width:none}.paper-v2 .report-table-wrap,.paper-v2 .journal-fig,.paper-v2 .journal-fig-wrap{break-inside:avoid}}
.report-sub{color:#4f6460;font-size:14px;margin:0}
.report-cover>small{color:#08796c;font-weight:600;letter-spacing:.02em}
.report-badges{display:flex;flex-wrap:wrap;gap:6px;margin-top:4px}
.report-badge{font-size:12px;padding:3px 9px;border-radius:999px;background:#edf4f2;color:#2c524b;border:1px solid #d5e5e1}
.report-badge.primary{background:#08796c;color:#fff;border-color:#08796c}
.report-badge.ok{background:#e6f5ee;color:#0b6b4a;border-color:#b8e1ce}
.report-badge.warn{background:#fff6e6;color:#8a4f06;border-color:#f0d29c}
.report-kpi{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px}
.report-kpi>div{background:#f4faf8;border:1px solid #dbeae5;border-radius:10px;padding:12px 14px;display:grid;gap:2px}
.report-kpi strong{font-size:21px;color:#056353}
.report-toc{display:flex;flex-wrap:wrap;gap:8px 14px;padding:10px 14px;background:#f8fbfa;border:1px solid #e2ecea;border-radius:9px;font-size:13px}
.report-toc a{color:#08796c;text-decoration:none}
.report-sec{display:grid;gap:10px;margin-top:6px}
.report-sec h3{font:700 18px/1.4 "Songti SC","SimSun",serif;color:#123c36;margin:10px 0 2px;border-left:3px solid #08796c;padding-left:10px}
.report-sec p{margin:0;text-align:justify}
.report-list{margin:0;padding-left:20px;display:grid;gap:6px}
.report-callout{padding:13px 16px;border-radius:9px;border-left:4px solid #08796c;background:#f3f9f7;display:grid;gap:4px}
.report-callout.warn{border-color:#c9821f;background:#fff8ec}
.report-callout.info{border-color:#536b8c;background:#f4f7fb}
.report-callout p{margin:0}
.report-quote{margin:4px 0;padding:12px 16px;background:#f6faf9;border-left:3px solid #82b5ab;font-style:italic;color:#2e4844}
.report-quote cite{display:block;font-style:normal;font-size:12px;color:#5e726e;margin-top:4px}
.report-table-wrap{margin:6px 0;break-inside:avoid}
.report-table-wrap figcaption{font-weight:600;font-size:14px;margin-bottom:6px;color:#163d37}
.three-line-table{width:100%;border-collapse:collapse;border-top:2px solid #172723;border-bottom:2px solid #172723;font-size:13px}
.three-line-table thead th{border-bottom:1px solid #172723;padding:7px 10px;text-align:left;background:#f8fbfa}
.three-line-table td{padding:7px 10px;border-bottom:1px solid #edf2f0;text-align:left}
.table-note{display:block;color:#5c6f6b;font-size:12px;margin-top:4px}
.cite-chip{font:600 11px/1.2 monospace;background:#e5f3ef;color:#086e60;border:1px solid #bcdbd4;border-radius:4px;padding:1px 5px;cursor:default}
.report-split{display:grid;grid-template-columns:1fr 1fr;gap:14px;break-inside:avoid}
.report-appendix{border-top:1px solid #d5e2df;padding-top:10px}
@media print{body{background:#fff;padding:0}.paper-report{border:0;border-radius:0;padding:0;max-width:none;box-shadow:none}.report-toc{display:none}.report-callout,.report-table-wrap,.report-quote,.report-split{break-inside:avoid}h3{break-after:avoid}@page{margin:16mm 14mm}}
@media(max-width:700px){body{padding:10px}.paper-report{padding:18px}.report-split{grid-template-columns:1fr}}
`
  return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>' + title + '</title><style>' + css + '</style></head><body>' + inner + '</body></html>'
}
