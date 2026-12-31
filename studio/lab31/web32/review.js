import {renderExpertReportHtml, wireReceiptInspector, buildMarkdown, buildStandaloneHtml} from './report_render.js'
// Values and denominators all originate from the committed snapshot projection.
export async function render(ctx,pack){
 const {W,api,draw,btn,esc,home,modal,submit,close,toast,download,act,main,$,icons}=ctx
 const d=await api('dashboard')
 if(!ctx.valid())return
 const rows=d.series,first=rows[0],last=rows.at(-1),plan=d.plan,metric=plan.indicators[plan.primary],ratio=metric.unit==='比例',groups=plan.design==='random'
 const name=x=>home.theories[x.id]?.name_zh||x.title||x.id
 const has=k=>d.plans.some(x=>x.id===k)
 const fmt=(v,p=ratio)=>v==null?'NA':p?(v*100).toFixed(1)+'%':Number(v.toFixed(2)).toLocaleString()
 const val=(stat,p=ratio)=>fmt(stat.value,p)+' · n='+stat.n
 const money=x=>'¥'+(x/1e6).toFixed(6)
 const table=(head,body)=>'<div class="table"><table><thead><tr>'+head.map(k=>'<th>'+esc(k)+'</th>').join('')+'</tr></thead><tbody>'+body.map(row=>'<tr>'+row.map(v=>'<td>'+esc(v??'NA')+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>'
 const details=(title,html)=>'<details class="definition"><summary>'+esc(title)+'</summary>'+html+'</details>'
 const title=esc(plan.question)
 const keys=groups?['all','treatment','control']:['all'],labels=['总体','处理','对照'],colors=['#007e70','#bd6639','#5367a4']
 const values=rows.flatMap(z=>keys.map(k=>z[k].value)).filter(x=>x!=null)
 const lo=ratio?0:Math.min(0,...values),hi=ratio?1:Math.max(1,...values)
 const pos=i=>56+710*i/Math.max(1,d.r),y=v=>191-(v-lo)*164/(hi-lo)
 const paths=keys.map((key,i)=>{
    let start=true,points='',marks=''
    for(const row of rows){
      let a=row[key];if(a.value==null){start=true;continue}
      points+=(start?'M':'L')+pos(row.round)+' '+y(a.value)+' ';start=false
      marks+='<circle cx="'+pos(row.round)+'" cy="'+y(a.value)+'" r="4" fill="'+colors[i]+'" stroke="white" data-a="moment:'+row.round+'"><title>'+labels[i]+' · '+val(a)+'</title></circle>'
    }
    return '<path d="'+points+'" fill="none" stroke="'+colors[i]+'" stroke-width="2.6"/>'+marks
 }).join('')
 const curve=values.length?'<svg class="curve" viewBox="0 0 800 225" role="img" aria-label="主指标变化，逐轮值见下表">'+[0,.25,.5,.75,1].map(f=>'<path d="M56 '+(191-f*164)+'h710" stroke="#e3edea"/><text x="48" text-anchor="end" y="'+(195-f*164)+'">'+fmt(lo+(hi-lo)*f)+'</text>').join('')+(plan.at<=d.r?'<path stroke="#95a6a2" stroke-dasharray="4 5" d="M'+pos(plan.at)+' 25v166"/><text x="'+pos(plan.at)+'" text-anchor="middle" y="15">投放</text>':'')+paths+rows.map(x=>'<text x="'+pos(x.round)+'" text-anchor="middle" y="212">'+x.round+'</text>').join('')+'</svg>':'<p>当前没有符合分母定义的测量值。</p>'
 const evidence=table(['轮次','总体','处理','对照','对照污染','当轮表达','累计表达','公开支持','私人支持'],rows.map(x=>[x.round,val(x.all),val(x.treatment),val(x.control),groups?x.leak:null,x.spoken,x.ever,val(x.public,true),val(x.private,true)]))
 const metricBox=(k,v,n)=>'<div><small>'+esc(k)+'</small><strong>'+esc(v)+'</strong><small>'+esc(n)+'</small></div>'
 const attempts=Object.entries(d.sources).reduce((n,[k,v])=>n+(['rule','rule_fallback'].includes(k)?0:v),0)
 const receipts=details('逐轮回执与决策来源',table(['轮次','计划模型','通过','原定规则','技术补齐','当轮沉默','尝试','异常原因','估算','待核'],d.round_receipts.map(x=>[x.round,x.planned,x.validated,x.rules,x.fallback,x.silent,x.attempts,JSON.stringify(x.reasons),money(x.used),money(x.held)])))
 const headline='<div class="brief"><small>虚拟实验 · '+esc(d.b)+'　/　种子 '+d.seed+'　/　已提交 '+d.head+' 轮　/　观察至第 '+d.r+' 轮</small><h2>'+title+'</h2><p>'+esc(d.plans.map(name).join(' · ')||'自然演化')+'　·　'+(groups?'随机处理与对照':'单组描述')+'　·　'+esc(metric.name)+'</p></div>'
 const flow=d.diffusion||[],end=flow.at(-1)
 const total=k=>flow.reduce((v,row)=>v+row[k],0)
 const diffusion=!end?'':'<section class="sheet stack" data-diffusion><h2>政策如何传开</h2>'+
    '<div class="figures">'+metricBox('累计获知',end.aware+' / '+d.n,'按首次获知轮次去重')+
    metricBox('官方直接触达',total('direct')+' 人','首次从通告获知')+
    metricBox('经居民首次获知',total('indirect')+' 人','居民间共送达 '+total('delivered')+' 条')+
    metricBox('参与讨论',end.speakers+' 人','关系圈发言 '+total('public')+' 条 · 单人消息 '+(total('single')+total('replies'))+' 条')+'</div>'+
    '<p>关系圈发言只有部分邻居能收到。单人回复只发给原来信者，向机构咨询不计入居民讨论。沉默不表示反对。</p>'+
    (total('no_path')?'<p>有 '+total('no_path')+' 条定向消息缺少可用路径，未进入送达环节。</p>':'')+
    details('逐轮查看发言与送达',
      '<h3>本轮发出的政策消息</h3>'+table(['轮次','关系圈','单人回复','其他单发','发给机构'],flow.map(a=>[a.round,a.public,a.replies,a.single,a.desk]))+
      '<h3>本轮收到的政策消息</h3><p>上轮居民发言在本轮尝试送达。观察截止轮发出的消息尚无下一轮回执。接触机会按发送者与接收者配对计数，送达可能重复，新增获知按人计。</p>'+
      table(['轮次','定向无路','定向未接触','接触机会','收件超限','实际送达','官方新增','居民传播新增','累计获知'],
         flow.map(a=>[a.round,a.no_path,a.missed,a.contacts,a.capped,a.delivered,a.direct,a.indirect,a.aware])))+'</section>'
 const figures='<div class="figures">'+metricBox(metric.name,fmt(last.all.value),'有效 '+last.all.n+' / '+d.n)+metricBox('模型覆盖',fmt(attempts/(d.n*d.r),true),attempts+' 个决策 · 规则补齐 '+(d.sources.rule_fallback||0))+metricBox('推演估算',money(d.used),d.attempts+' 次请求 · 异常 '+d.errors)+metricBox('待核费用上界',money(d.unknown),'本分支路径 · 含祖先')+'</div>'
 const chart='<section class="sheet"><div class="row spread"><h2>'+esc(metric.name)+' · 逐轮变化</h2><div class="row">'+keys.map((_,i)=>'<b style="color:'+colors[i]+'">● '+labels[i]+'</b>').join('')+'</div></div><small>'+esc(metric.formula)+' · 分母为'+esc(metric.denominator)+' · 空缺不连线</small>'+curve+'<div class="moments"><small>回到事件</small>'+rows.map(x=>btn('moment:'+x.round,'第 '+x.round+' 轮')).join('')+'</div>'+details('查看数值、分母和定义','<p>公开支持仅统计当轮发言者明确支持的比例。私下支持为已知晓且态度高于 6000 分点者占知晓者比例。对照污染按对照组已获知人数计。</p>'+evidence)+'</section>'
 const bars=(z)=>'<div class="stackbar">'+z.hist.map((a,i)=>'<i style="width:'+100*a/d.n+'%;background:'+['#b65f4a','#c2cecf','#007e70'][i]+'"></i>').join('')+'</div>'
 let theory=''
 if(has('polarization'))theory+='<section class="sheet"><h2>私态分布 · 基线与观察轮</h2><small>反对 / 中立 / 支持 · 全体，包括未获知者的潜在分值</small>'+bars(first)+bars(last)+details('查看分布与偏离中点的均值',table(['轮次','反对','中立','支持','平均绝对距离'],rows.map(x=>[x.round,...x.hist,x.distance])))+'</section>'
 if(has('spiral'))theory+='<section class="sheet"><h2>公开与私下支持</h2><p>公开 '+val(last.public,true)+'　私下 '+val(last.private,true)+'</p><small>两种分母不同，沉默不能当反对。无发言时公开比例为 NA。</small>'+details('逐轮差值及发言人数',table(['轮次','公开减私下','当轮表达','累计表达'],rows.map(x=>[x.round,x.public.n&&x.private.n?fmt(x.public.value-x.private.value,true):'NA',x.spoken,x.ever])))+'</section>'
 if(has('two_step'))theory+='<section class="sheet"><h2>机构 → 领袖 → 居民</h2><p>'+d.path_count+' 条连通路径 · 有上游的社交送达 '+d.edges+' 条 · 最深 '+d.max_depth+' 跳</p>'+details('仅计固定高入度者的实际转发 · 前 25 条',table(['轮次','领袖','接收者','上游收件','收件'],d.paths.map(x=>[x.round,x.leader,x.to,x.upstream,x.receipt])))+'</section>'
 const repeat=d.saved.find(x=>x.kind==='repeats'),analysis=d.saved.find(x=>x.kind==='analysis')
 const scan=has('zealot')
 const hasStance=!!repeat?.results?.[0]?.private_series
 const heatSpec=(mode)=>{
  if(mode==='private')return {key:'private_series',label:'私态支持（>6000）',pct:true,scale:1}
  if(mode==='distance')return {key:'distance_series',label:'偏离中点均值',pct:false,scale:5000}
  return {key:'series',label:metric.name,pct:ratio,scale:ratio?1:10000}
 }
 const renderHeat=(mode)=>{
  const sp=heatSpec(mode)
  const levels=[...new Set(repeat.results.map(z=>z.share))]
  const seeds=[...new Set(repeat.results.map(z=>z.seed))]
  const rowVals=lv=>repeat.results.filter(x=>x.share===lv).map(z=>z[sp.key].at(-1).value)
  const invariant=scan&&mode==='primary'&&levels.length>1&&new Set(levels.map(lv=>JSON.stringify(rowVals(lv)))).size===1
  const switchBtns=hasStance&&scan?'<div class="row heat-tabs">'+[['primary','主指标'],['private','私态支持'],['distance','偏离中点']].map(([k,t])=>'<button type="button" class="'+(k===mode?'on':'outline')+'" data-heat="'+k+'">'+t+'</button>').join('')+'</div>':''
  const tip=invariant?'<small class="heat-note">当前主指标「'+esc(metric.name)+'」在本组条件下不随坚定比例变化；可切换查看「私态支持」或「偏离中点」。</small>':''
  const head='<div class="heat heat-head"><span></span>'+seeds.map(sd=>'<span>种子 '+sd+'</span>').join('')+'</div>'
  return '<small>当前指标：'+esc(sp.label)+' · 种子 101–105 · 独立离线重复的最小至最大值，不是置信区间</small>'+switchBtns+tip+head+levels.map(level=>{
    const runs=repeat.results.filter(x=>x.share===level)
    const range=i=>{let vs=runs.map(x=>x[sp.key][i].value).filter(v=>v!=null);return vs.length?fmt(Math.min(...vs),sp.pct)+' – '+fmt(Math.max(...vs),sp.pct):'NA'}
    return '<div class="heat"><b>'+(level===null?'原方案':level/100+'%')+'</b>'+runs.map(z=>{const a=z[sp.key].at(-1);return '<span title="种子 '+z.seed+' · '+val(a,sp.pct)+'" style="background:rgba(0,133,114,'+(a.value==null?0:.06+.24*Math.min(1,Math.abs(a.value)/sp.scale))+')">'+fmt(a.value,sp.pct)+'</span>'}).join('')+'</div>'+details('该组逐轮范围',table(['轮','范围',...runs.map(x=>x.seed)],rows.map(x=>[x.round,range(x.round),...runs.map(z=>val(z[sp.key][x.round],sp.pct))])))
  }).join('')
 }
 let repl='<h2>'+(scan?'坚定者 '+last.fixed+' / '+d.n+' · 比例扫描':'重复种子范围')+'</h2>'
 if(repeat){
    repl+='<div id="heatBody">'+renderHeat('primary')+'</div>'
 }else repl+=d.mode==='abm'&&d.b==='main'?'<p>按同一规则设计重建五个种子的社会，'+(scan?'扫描 0%、5%、10%、20% 的固定比例。':'比较主指标范围。')+'</p>'+btn('againSeeds','运行离线重复','repeat-2','outline'):'<p>本实验没有可合并的独立重复。离线规则主分支可运行种子扫描。</p>'
 const other='<section class="sheet"><h2>群体差异</h2><small>仅列有效人数不少于 5 的组。按职业、收入或社区分别分组。</small>'+table(['分组',metric.name,'有效人数'],Object.entries(d.groups).map(([k,v])=>[k.replace('occupation','职业').replace('income_band','收入').replace('community_id','社区'),fmt(v.value),v.n]))+'</section>'
 const survey=(W.social?'<section class="sheet"><h2>深度访谈 · 虚拟角色</h2>'+btn('page:2','查看典型与反例'):'<section class="sheet"><h2>问卷与访谈</h2>'+(d.surveys.length?table(['轮次','总体','邀请','回应','至少一道有效'],d.surveys.map(x=>[x.round,d.n,x.invited,x.responded,x.valid])):'<p>本分支暂无已发问卷。</p>'))+d.interviews.map(z=>details(z.person+' · 第 '+z.round+' 轮 · '+z.question,'<p>'+esc(z.answer)+'</p><small>'+esc(z.source+' · '+z.ids.join(' '))+'</small>'+btn('moment:'+z.round+':'+z.person,'查看快照'))).join('')+'</section>'
 const diff=last.treatment.n&&last.control.n?last.treatment.value-last.control.value:null
 const finding=diff==null||!groups||d.r<plan.at?'没有可解释的同期处理与对照比较。':'观察轮的处理组减对照组为 '+fmt(diff)+'。'+(plan.direction==='uncertain'?'未预设方向。':!diff?'无观测差异。':(diff>0)===(plan.direction!=='lower')?'描述方向与预设相符。':'描述方向与预设相反。')
 const note=['# '+plan.question,'虚拟实验，仅作机制描述。'+d.x+' / '+d.b+' / R'+d.r+' / '+d.evidence,'## 数据依据','轮次 | 主指标 | 处理 | 对照 | 污染人数','---|---|---|---|---',...rows.map(x=>[x.round,val(x.all),val(x.treatment),val(x.control),groups?x.leak:'NA'].join('|')),'## 理论与设计',d.plans.map(x=>name(x)+' · '+(home.theories[x.id]?.assumption_zh||x.hypothesis)).join('；')||'自然演化基线',metric.name+'，'+metric.formula+'。'+(groups?'随机分组，存在网络外溢风险。':'单组观察。'),'## 结果与解释',...(analysis?.rounds||[d.r]).map(i=>'第 '+i+' 轮，'+metric.name+'为 '+val(rows[i].all)+'。'),finding,'机制支持程度仍不确定。仅凭时序变化无法区分传播、选择与测量效应。','## 竞争解释及局限',...(analysis?.notes||['未观察到的态度不能当反对。共享祖先的分支并不独立。']),'## 后续实验','配对重复种子、预注册负控并报告缺失。若使用 DID，需另核对平行趋势、污染与标准误。',analysis?'证据选读由 '+analysis.provider+' / '+analysis.model+(analysis.thinking_effort==='max'?'（最高档思考）':analysis.thinking_policy==='on'?'（思考模式）':'')+' 完成，正文按验证数据编排。':'本地模板，未调用模型。']
 const experts=d.expert_reports||[]
 const latestExpert=experts[0]||null
 const isRecords=W.population.source==='CSS2023_RECORDS'
 const expertPanel=latestExpert
   ? '<details class="definition no-print"><summary>导出报告、研究包与补记</summary><div class="report-actions row">'+
     (latestExpert.package?btn('econPackage','下载 Stata 研究包','download','primary'):'')+
     btn('econNotes','编辑报告补记','file-text','outline')+
     (latestExpert.package?btn('exportWord','可编辑 Word','file-text','outline'):'')+
     (latestExpert.package?btn('exportLatex','LaTeX + BibTeX','download','outline'):'')+
     btn('exportExpertHtml','导出可打印 HTML','file-text','outline')+
     btn('printExpert','打印 / 存为 PDF','printer','outline')+
     btn('exportExpertMd','下载 Markdown','download','outline')+
     btn('exportExpertJson','回执 JSON','download')+
     (experts.length>1?'<small class="muted">已保存 '+experts.length+' 份深度报告（当前显示最新）</small>':'')+
     '</div></details><div id="expertMount">'+renderExpertReportHtml(latestExpert)+'</div>'
   : '<p class="muted">在本机运行 Stata 18 MP（多估计量交叉稳健性、八大理论专项检验、500 次置换与 BH-FDR），生成含摘要、期刊网格表、统计图、ODD+LLM 和参考文献的完整学术论文。默认零云端费用。</p>'
 const footer='<section class="sheet'+(latestExpert?' report-flat':'')+' stack"><div class="row spread"><h2>深度分析报告与研究材料</h2><div class="row">'+btn('expertSettings','专家模型设置','settings-2','outline')+btn('generateExpert',isRecords?'生成本机复算报告':'生成深度分析报告','sparkles','primary')+'</div></div><small>'+esc(d.evidence.slice(0,16))+' · 本次仅描述模拟机制。'+(isRecords?'实录模式仅允许本机隔离 Argoism / Stata 复算，不外发个体记录。':'专家模型与模拟模型独立配置，默认 DeepSeek Flash 最高档思考。')+'</small>'+expertPanel+'<details class="definition"><summary>基础模板稿、模型选读与导出包</summary>'+details('阅读基础分析稿','<p>'+esc(note.join('\n\n')).replaceAll('\n','<br>')+'</p>')+'<div class="row">'+btn('draftFile','下载基础稿','file-text','outline')+(!analysis&&!isRecords?btn('analyzeStudy','模型选读（计费）','sparkles','link'):'')+btn('report','复现 JSON','download')+btn('csv','逐轮 CSV','download')+btn('teaching','教学报告','file-text')+'</div>'+pack+details('查看规则版本与核对记录','<p>'+esc(JSON.stringify(d.plans))+'</p><p>局部核对 '+d.proofs.length+' 批，不涉及自然语言或现实效度。</p>'+table(['轮','阶段','清单摘要'],d.proofs.map(x=>[x.round,x.stage,x.manifest_hash.slice(0,16)])))+'</details></section>'
 draw('实验复盘','<div class="review">'+(W.social?footer:'')+headline+figures+diffusion+chart+receipts+theory+(W.social||home.modern?'':'<section class="sheet">'+repl+'</section>')+'<div class="grid">'+other+survey+'</div>'+(W.social?'':footer)+'</div>')
 const wire=(a,cb)=>{const el=main.querySelector('[data-a='+a+']');if(el)el.onclick=async ev=>{ev.stopPropagation();el.disabled=true;try{await cb(el)}catch(e){toast(e.message)}finally{el.disabled=false}}}
 if(latestExpert){
   const noteKey='econ-note-'+(latestExpert.package||latestExpert.evidence)
   latestExpert.notes=localStorage.getItem(noteKey)||''
   wire('econNotes',()=>modal('编辑研究者补记','<div class="stack"><small>补记保存在本机浏览器，会随报告导出。统计原表保持锁定，全文可下载 Markdown 编辑。</small><textarea name="notes" maxlength="12000">'+esc(latestExpert.notes)+'</textarea>'+submit('保存补记')+'</div>',fd=>{localStorage.setItem(noteKey,String(fd.notes||''));close();return act('view')}))
   wire("exportWord",async()=>{
     const res=await fetch("/api/paperWord",{method:"POST",headers:{"X-Lab":"31","Content-Type":"application/json"},body:JSON.stringify({exp:W.exp,b:W.b,r:d.r,package:latestExpert.package,notes:latestExpert.notes,cite_style:latestExpert.cite_style||latestExpert.report?.cite_style||'gb',cmd:crypto.randomUUID()})})
     if(!res.ok)throw Error("Word 导出失败")
     const link=document.createElement("a");link.href=URL.createObjectURL(await res.blob());link.download="FisherLab-Paper-R"+d.r+".docx";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000)
   })
   wire("exportLatex",async()=>{
     const res=await fetch("/api/paperLatex",{method:"POST",headers:{"X-Lab":"31","Content-Type":"application/json"},body:JSON.stringify({exp:W.exp,b:W.b,r:d.r,package:latestExpert.package,cite_style:latestExpert.cite_style||latestExpert.report?.cite_style||'gb',cmd:crypto.randomUUID()})})
     if(!res.ok)throw Error("LaTeX 导出失败")
     const link=document.createElement("a");link.href=URL.createObjectURL(await res.blob());link.download="FisherLab-LaTeX-R"+d.r+".zip";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000)
   })
   wire('econPackage',async()=>{
     const res=await fetch('/api/econPackage',{method:'POST',headers:{'X-Lab':'31','Content-Type':'application/json'},body:JSON.stringify({exp:W.exp,b:W.b,r:d.r,package:latestExpert.package,cmd:crypto.randomUUID()})})
     if(!res.ok)throw Error((await res.json()).message_zh||'研究包不可用')
     const link=document.createElement('a');link.href=URL.createObjectURL(await res.blob());link.download='FisherLab-Stata-R'+d.r+'.zip';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000)
   })
   const mount=$('#expertMount')
   if(mount){wireReceiptInspector(mount,latestExpert,modal)}
   wire('exportExpertHtml',()=>download('FisherLab-Report-'+d.b+'-R'+d.r+'.html',buildStandaloneHtml(latestExpert)))
   wire('exportExpertMd',()=>download('FisherLab-Report-'+d.b+'-R'+d.r+'.md',buildMarkdown(latestExpert)))
   wire('exportExpertJson',()=>download('FisherLab-Receipts-'+d.b+'-R'+d.r+'.json',latestExpert))
   wire('printExpert',()=>{
     const html=buildStandaloneHtml(latestExpert)
     const w=window.open('','_blank')
     if(!w){download('FisherLab-Report-'+d.b+'-R'+d.r+'.html',html);return toast('已下载可打印 HTML，浏览器中打开后按 Ctrl+P 存为 PDF')}
     w.document.open();w.document.write(html);w.document.close()
     setTimeout(()=>{try{w.focus();w.print()}catch{}},300)
   })
 }
 wire('expertSettings',async()=>{
   const [ec,env]=await Promise.all([api('expertConfig'),api('argoismStatus')])
   const names={deepseek:'DeepSeek 官方',qwen:'千问 · 百炼北京',glm_flash:'智谱 GLM-4.7-Flash（免费）',openai:'OpenAI 官方',compatible:'OpenAI 兼容服务'}
   const curVendor=ec.preset==='glm_flash'?'glm_flash':(ec.vendor||'deepseek')
   const keyNote=ec.key_source==='sim_reused'?'当前可自动复用同服务商推演凭证':ec.key_source==='env'?'当前检测到 DEEPSEEK_API_KEY 环境凭证':ec.configured?'已单独配置专家凭证':'未配置凭证（可留空复用同源推演凭证）'
   const envHtml='<div class="env-grid">'+
     '<span>隔离 Argoism：<b>'+(env.argoism_available?'可用':'不可用')+'</b></span>'+
     '<span>Stata 18：<b>'+(env.stata_available?'可用':'不可用')+'</b></span>'+
     '<span>Git (Argoism /runs)：<b>'+(env.git_available?'可用':'缺失 · 自动直连 Stata 18')+'</b></span>'+
     '<span>Python pandas/numpy：<b>'+(env.pandas_available&&env.numpy_available?'可用':'部分缺失')+'</b></span>'+
     '</div>'
   modal('专家模型与 Argoism 设置','<section class="modelSetup">'+
     envHtml+
     '<div class="grid"><label>服务商<select name="vendor">'+Object.entries(names).map(([k,t])=>'<option value="'+k+'"'+(k===curVendor?' selected':'')+'>'+t+'</option>').join('')+'</select></label>'+
     '<div id="expModelBox"></div></div>'+
     '<div id="expCustomBox"></div>'+
     '<label>专家 API Key · <small>'+esc(keyNote)+'</small><input name="key" type="password" autocomplete="off" placeholder="留空则尝试复用同源凭证或已保存专家凭证"></label>'+
     '<label>独立报告预算上限 ¥<input name="cash" type="number" min="0" step="0.01" value="'+((ec.budget?.max_cost_micro_cny??1000000)/1e6)+'" required></label>'+
     '<label class="line"><input name="allow_argoism" type="checkbox"'+(ec.allow_argoism!==false?' checked':'')+'>允许隔离 Argoism 快照托管，专家仅读取统计摘要</label>'+
     '<label class="line"><input name="exception" type="checkbox"'+(ec.exception?' checked':'')+'>允许例外模型（如非思考 Character 模型，默认关闭）</label>'+
     '<label class="line"><input name="paid" type="checkbox"'+(ec.paid?' checked':'')+'>允许在确认弹窗后按预算调用专家模型</label>'+
     '<small>报告分析默认开启最高档思考模式（DeepSeek: reasoning_effort=max；Qwen3.7-Flash: thinking_budget=131072；GLM-4.7-Flash: thinking=enabled），与模拟推演模型完全独立。</small>'+
     '</section><div class="modelActions">'+submit('保存专家设置')+'</div>',async formData=>{
       const vendor=formData.vendor
       const body={
         vendor,
         model:formData.model,
         endpoint:formData.endpoint||'',
         key:(formData.key||'').trim(),
         local:!!formData.local,
         free_confirmed:vendor==='glm_flash'||!!formData.free_confirmed,
         allow_argoism:!!formData.allow_argoism,
         exception:!!formData.exception,
         paid:!!formData.paid,
         currency:formData.currency||'CNY',
         fx:formData.fx?Number(formData.fx):1,
         price_in:formData.price_in?Number(formData.price_in):undefined,
         price_out:formData.price_out?Number(formData.price_out):undefined,
         budget:{max_cost_micro_cny:Math.round((Number(formData.cash)||0)*1e6)},
       }
       const saved=await api('expertConfig',body)
       close();toast('专家模型已保存：'+saved.model+'（'+(saved.thinking_effort==='max'?'最高档思考':saved.thinking_policy||'默认')+'）')
     })
   const vSel=$('dialog [name=vendor]')
   const syncExp=()=>{
     const v=vSel.value
     $('#expModelBox').innerHTML=v==='deepseek'
       ? '<label>模型<select name="model"><option value="deepseek-flash"'+(ec.model==='deepseek-flash'?' selected':'')+'>DeepSeek Flash（默认）</option><option value="deepseek-v4-pro"'+(ec.model==='deepseek-v4-pro'?' selected':'')+'>DeepSeek V4 Pro</option></select></label>'
       : v==='qwen'
         ? '<label>模型<select name="model"><option value="qwen3.7-flash"'+(ec.model==='qwen3.7-flash'?' selected':'')+'>Qwen3.7-Flash</option><option value="qwen-flash-character"'+(ec.model==='qwen-flash-character'?' selected':'')+'>Qwen-Flash-Character（需勾选例外）</option></select></label>'
         : v==='glm_flash'
           ? '<label>模型<input name="model" value="glm-4.7-flash" readonly></label>'
           : '<label>模型 ID<input name="model" value="'+esc(ec.model||'')+'" required></label>'
     $('#expCustomBox').innerHTML=v==='compatible'
       ? '<label>接口地址<input name="endpoint" type="url" value="'+esc(ec.endpoint||'')+'" placeholder="https://host/v1" required></label><div class="grid"><label>输入单价(¥/M)<input name="price_in" type="number" step="any" required></label><label>输出单价(¥/M)<input name="price_out" type="number" step="any" required></label></div>'
       : ''
   }
   vSel.onchange=syncExp;syncExp()
 })
 wire('generateExpert',async el=>{
   const [ec,env]=await Promise.all([api('expertConfig'),api('argoismStatus')])
   const canCloud=!isRecords&&!home.qa
   const tipModel=ec.model||'deepseek-flash'
   const envLine=env.argoism_available?'隔离 Argoism 可用 · Stata 18 '+(env.stata_available?'可用':'不可用')+' · Git '+(env.git_available?'可用':'缺失（直连 Stata 18）'):'仅本地沙箱'
   modal(isRecords?'生成本机隔离复算报告':'生成深度分析报告',
     '<div class="stack">'+
     '<p class="notice">'+esc(envLine)+' · 零正式 Argoism 写入</p>'+
     '<label>分析范围<select name="dep">'+(W.social?'<option value="all" selected>全量内禀指标分析（推荐 · 含 BH-FDR q 与 500 置换）</option>':'')+'<option value="y">已冻结主指标 · '+esc(metric.name||plan.primary)+'</option><option value="attitude_bp">态度分值</option><option value="trust_bp">信任分值</option><option value="y_happiness">模拟幸福感</option>'+(W.social?'<option value="y_impact">动态影响</option>':'')+'<option value="blend">自定义 · 全期态度与信任加权</option><option value="y_custom">原契约自定义指标（仅获知后）</option><option value="y_participation">行动参与</option><option value="y_voice">表达选择</option><option value="y_reach">信息触达</option></select></label>'+
     '<label>仅全期自定义适用 · 态度权重（%，余下为信任）<input name="weight" type="number" min="0" max="100" step="1" value="50"></label>'+
     '<label>参考文献体例<select name="cite_style"><option value="gb" selected>GB/T 7714-2015（中文顶刊顺序编码）</option><option value="apa">APA 7th（国际期刊作者-年制）</option></select></label>'+
     '<details class="definition"><summary>导入外部理论假说（可选 · 仅作待检框架，不改模拟规则）</summary><textarea name="imported_theories" rows="4" maxlength="6000" placeholder="- 理论名（作者, 年份）：核心假设陈述&#10;或粘贴 JSON 数组 [{name, source, proposition, direction, channel}]"></textarea></details>'+
     '<small>'+(groups?'按原随机分派估计 ITT' :'按首次获知估计暴露关联，获知本身不可作为结果')+' · 固定 500 次置换。未满足识别条件时只给出诊断，不改动实验。</small>'+
     (canCloud?'<p><b>专家模型</b>：'+esc(ec.host+' · '+tipModel)+'（'+(ec.thinking_effort==='max'?'最高档思考':esc(ec.thinking_policy||'默认'))+'）</p><p><b>执行流程</b>：本机 Stata 复算，专家只读取统计摘要并解读。可选追问最多两轮查阅回执，禁止执行模型脚本。</p><label>可选追问（请勿输入个人信息）<input name="followup" maxlength="240"></label><p></p><p><b>独立预算上限</b>：¥'+(((ec.budget?.max_cost_micro_cny??1000000)/1e6).toFixed(2))+'（与模拟推演预算隔离）</p>':'<p>当前环境仅允许本机隔离 Argoism / Stata 18 确定性复算报告（零云端外发）。</p>')+
     '<label class="line"><input name="local_only" type="checkbox"'+(canCloud?' checked':' checked disabled')+'>仅运行本机 Argoism / Stata 复算报告（零云端调用，零费用）</label>'+
     '<label class="line"><input name="allow_argoism" type="checkbox" checked>启用隔离 Argoism 快照托管</label>'+
     (W.social?'<label class="line"><input type="checkbox" name="quotes">在本机报告与研究包中附逐字稿，按时间引用前 24 条。云端模式不附。</label>':'')+
     submit(canCloud?'确认并开始生成':'开始本机复算')+
     '</div>',
     async fd=>{
       const localOnly=!canCloud||!!fd.local_only
       if(!localOnly&&!ec.configured){
         close();toast('请先在「专家模型设置」中配置凭证（或勾选仅本机复算）。');return
       }
       close()
       el.disabled=true
       const origTxt=el.textContent
       try{
         await api('expertReport',{evidence:d.evidence,confirm:true,dep:fd.dep,weight:Number(fd.weight??50),cite_style:fd.cite_style||'gb',imported_theories:String(fd.imported_theories||'').trim(),followup:localOnly?"":fd.followup,quotes:localOnly&&!!fd.quotes,local_only:localOnly,allow_argoism:!!fd.allow_argoism})
         while(ctx.valid()){
           const j=await api('status')
           el.textContent=j.phase||'生成中…'
           if(!j.running){
             if(j.error)throw Error(j.error)
             toast('深度分析报告已生成')
             return act('view')
           }
           await new Promise(resolve=>setTimeout(resolve,800))
         }
       }finally{el.textContent=origTxt;el.disabled=false}
     }
   )
 })
 wire('draftFile',()=>download('FisherLab-'+d.b+'-R'+d.r+'.md',note.join('\n\n').replace(/\n\n(?=[^\n]*\|)/g,'\n')))
 wire('againSeeds',async el=>{await api('repeats',{evidence:d.evidence});while(ctx.valid()){const j=await api('status');if(!j.running){if(j.error)throw Error(j.error);return act('view')}el.textContent='已完成 '+j.done+' / '+j.total;await new Promise(resolve=>setTimeout(resolve,400))}})
 wire('analyzeStudy',async()=>{let z=await api('config');if(!z.paid)return act('settings');modal('授权模型选读','<p>'+esc(z.host+' · '+z.model)+'。将启用最高档思考模式（DeepSeek: reasoning_effort=max；Qwen3.7-Flash: thinking_budget=131072；GLM-4.7-Flash: thinking=enabled），仅发送已冻结的逐轮汇总、机制编号、覆盖和缺失。共用实验余额，最多三次尝试。</p>'+submit('确认计费并生成'),async()=>{await api('analysis',{evidence:d.evidence,confirm:true});close();await act('view')})})
 const bindHeat=()=>{const box=$('#heatBody');if(!box)return;box.querySelectorAll('[data-heat]').forEach(el=>el.onclick=()=>{box.innerHTML=renderHeat(el.dataset.heat);bindHeat()})}
 bindHeat()
}

