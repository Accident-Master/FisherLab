import {eventTable,eventPlot} from './event_view.js'
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
const num=x=>!Number.isFinite(x)?'—':x!==0&&(Math.abs(x)<.0001||Math.abs(x)>1e6)?x.toExponential(3):String(+x.toFixed(5))
const label={all:'全量内禀指标',blend:'全期自定义',out:'所选指标',digital_access:'数字接入',cost_sensitivity:'成本敏感',peer_sensitivity:'同伴敏感',verify_tendency:'核验倾向',received:'收件数',expressed:'公开表达',completed:'已行动',queued:'行动中',seen:'实际获知',attitude_bp:'态度',trust_bp:'信任',happiness_bp:'内禀幸福感',satisfaction_bp:'事件满意度',y_impact:'动态影响',y_happiness:'模拟幸福感',y_satisfaction:'事件满意度',y_voice:'表达选择',y_reach:'信息触达',y_custom:'自定义',y_participation:'行动参与',y_private:'私态',y_public:'公开支持',pooled:'混池',unit:'个体固定',TWFE:'双向固定',ITT:'分派 ITT',CS:'交错暴露',first_stage:'分派→获知',early:'伪时点',baseline_trend:'基线信任趋势',wild_cluster:'社区野生自助法',pre_F:'事前联合 F',cohort_pre:'队列事前 χ²',none:'无',id:'个体','id+t':'个体＋轮次',pairs:'配对差分',comm:'社区',dynamic:'动态'}
function title(x){
 for(const [s,l] of [['_high','高'],['_low','低'],['_diff','组差']])if(x.endsWith(s))return (label[x.slice(0,-s.length)]||x)+ ' · '+l
 return label[x]||x
}
export function summary(p){
 if(!p)return ''
 const m=p.main
 return '<div class="econ-head"><strong>'+esc(p.design==='random'?'随机分派 · ITT':'自然观察 · 暴露关联')+'</strong><span>'+esc(title(p.dep==='y'?'y_'+p.primary:p.dep))+'　R0–R'+esc(p.end)+' ／ 截止 R'+esc(p.head)+'</span></div>'+
 (m?'<div class="econ-est"><span>主估计 <b data-estimate>'+num(m.coef)+'</b></span><span>95% 区间　'+num(m.lo)+' 至 '+num(m.hi)+'</span><span>p　'+num(m.p)+'</span><span>居民　'+p.used+' / '+p.n+'</span></div>':'')+
 '<p class="econ-source">'+esc(p.build)+' · 面板 '+esc(p.data_sha256?.slice(0,16))+' · 获知未知 '+num(p.unknown)+' 人 · 截止未获知 '+num(p.never)+' 人 · 社交收件 '+num(p.social)+' / 机构收件 '+num(p.institution)+'</p>'+supportGrid(p)
}
export function econTable(d,p){
 const r=d.rows||[]
 if(d.section==='multi_summary')return {head:['内禀指标','N / 居民 (截止)','主估计','SE','95% 置信区间','原始 p','BH-FDR q','Holm p','500 置换 p (尾数)','状态'],rows:r.map(a=>[title(a.outcome),(a.n??'—')+' / '+(a.units??'—')+' (R'+(a.end_r??'—')+')',num(a.coef),num(a.se),a.lo!=null&&a.hi!=null?'['+num(a.lo)+', '+num(a.hi)+']':'—',num(a.p),num(a.fdr_q),num(a.holm_p),a.perm_attempts?num(a.perm_p)+' ('+a.perm_extreme+'/'+a.perm_attempts+')':'—',a.rc===0&&a.reason==='ok'?'可估':({zero_variance:'无变异',no_support:'支持不足',no_obs:'无观测',too_few_units:'无R0基线',perm_mismatch:'核对不符',perm_or_coef_na:'无法推断'}[a.reason]||('rc='+a.rc))])}
 if(d.section==='post_desc')return {head:['条件指标','轮次','有效 n','均值','SD','中位数','Q1','Q3','最小','最大'],rows:r.map(a=>[title(a.outcome),a.round,a.n,num(a.mean),num(a.sd),num(a.median),num(a.q25),num(a.q75),num(a.min),num(a.max)])}
 if(d.section==='stats')return {head:['变量','N','均值','SD','最小','Q1','中位','Q3','最大','处理₀','对照₀','SMD','p'],rows:r.map(a=>[title(a.variable),...['n','mean','sd','min','q25','median','q75','max','treated','control','smd','p'].map(k=>num(a[k]))])}
 if(d.section==='perm')return {head:['种子','次数','失败','真实值','双侧尾数','经验 p'],rows:[[d.seed,d.attempts,d.failed,num(d.observed),d.extreme,num(d.p)]]}
 if(d.section==='event' && p)return eventTable(d,p)
 const head=['规格','项','估计','SE','下限','上限','p','N','固定效应','聚类 / G','R²','对照 n']
 const rows=r.filter(x=>!x.rc).map(a=>[title(a.model),a.term,num(a.coef),num(a.se),num(a.lo),num(a.hi),num(a.p),num(a.n),title(a.fe),title(a.cluster)+' / '+num(a.groups),num(a.r2),num(a.extra)])
 return {head,rows}
}
export function supplement(d){
 if(!d.section)return ''
 if(d.section==='multi_summary')return '<p class="econ-source">跨全部 '+num(d.tested_count)+' 项可检内禀指标计算 BH-FDR q 与 Holm p；每项均独立执行完整 500 次置换（固定种子 '+esc(d.seed)+'，双侧加一修正）。无变异/无支持项如实拒估。</p>'
 if(d.section==='post_desc')return '<p class="econ-source">事件/政策满意度仅对已获知者统计，未获知前严格为 NA，不进入事前事后 DID。</p>'
 const notes=(d.tests||[]).map(a=>title(a.test)+(a.p==null?' · 不可估计':(a.stat==null?'':'　统计量 '+num(a.stat)+'，df '+num(a.df))+'　p = '+num(a.p)))
 const failed=d.rows.filter(x=>x.rc)
 if(failed.length)notes.push('不可估计　'+failed.map(a=>title(a.model)+' '+(a.rc===2000?'观测或变异不足':a.rc===498?'共线或方差退化':'Stata r('+a.rc+')')).join('、'))
 if(d.section==='event')notes.push('Tm / Tp 为获知前 / 后相对轮次，evt 为原始轮次。G × R 为队列与轮次。区间缺失表示参照期或无法推断。')
 if(d.section==='perm'&&d.rule)notes.push(d.rule+'。经验 p 使用绝对值双侧尾数加一修正。')
 return notes.map(n=>'<p class="econ-source">'+esc(n)+'</p>').join('')
}
export function chart(d,p){
 if(!d||!p)return ''
 if(d.section==='event')return eventPlot(eventTable(d,p).pts)
 const perm=d.section==='perm',forest=d.section==='subgroup'
 const cap=perm?(p.design==='random'?'置换分布 · 双侧 p = ':'伪队列诊断 · 双侧尾部比例 = ')+num(d.p):forest?'分组估计与 95% 置信区间':'相对冲击轮次 · 95% 置信区间'
 const mark=(x,y,t,anchor='middle')=>'<text x="'+x+'" y="'+y+'" text-anchor="'+anchor+'">'+esc(t)+'</text>'
 const line=(x,y,a,b,c='#cddcd9',width=1)=>'<line x1="'+x+'" y1="'+y+'" x2="'+a+'" y2="'+b+'" stroke="'+c+'" stroke-width="'+width+'"/>'
 const dot=(x,y,h=false)=>'<circle cx="'+x+'" cy="'+y+'" r="4" stroke="#006557" stroke-width="2" fill="'+(h?'white':'#006557')+'"/>'
 let h=266,g='',v=d.values||[],note=''
 if(perm){
   if(v.length!==500||!Number.isFinite(d.observed))return ''
   const lo=Math.min(...v,d.observed),hi=Math.max(...v,d.observed),span=hi-lo||1,bins=Array(28).fill(0)
   for(const z of v)bins[Math.min(27,Math.floor((z-lo)*28/span))]++
   const peak=Math.max(...bins),x=42+616*(d.observed-lo)/span
   g+=line(42,220,658,220)+mark(42,245,num(lo),'start')+mark(658,245,num(lo+span),'end')
   bins.forEach((n,i)=>{const ht=n*161/peak;g+='<rect x="'+(42+22*i)+'" y="'+(220-ht)+'" width="21" height="'+ht+'" fill="#58978c"><title>'+n+' 次</title></rect>'})
   g+=line(x,38,x,220,'#b04d26',2)+mark(Math.max(105,Math.min(595,x)),25,'真实值 '+num(d.observed))+mark(34,64,peak,'end')+mark(34,220,'0','end')
   note='每柱为区间频数，共 '+v.length+' 次。橙线标记真实估计。'
 }else{
   let pts=(d.rows||[]).filter(a=>!a.rc&&a.lo!=null&&a.hi!=null&&(forest?!a.model.endsWith('_diff'):/^(T[mp]|evt)\d+$/.test(a.term))).map(a=>({...a,k:a.term.startsWith('evt')?Number(a.term.slice(3))-p.at:Number(a.term.slice(2))*(a.term.startsWith('Tm')?-1:1)}))
   if(!pts.length)return ''
   const lo=Math.min(0,...pts.map(a=>a.lo)),hi=Math.max(0,...pts.map(a=>a.hi)),span=hi-lo||1
   if(forest){
     h=pts.length*32+65
     const x=a=>178+410*(a-lo)/span
     g+=line(x(0),10,x(0),h-38)+mark(178,h-13,num(lo),'start')+mark(588,h-13,num(hi),'end')
     pts.forEach((a,i)=>{let y=25+i*32;g+=mark(8,y+5,title(a.model),'start')+line(x(a.lo),y,x(a.hi),y,'#18796b',2)+dot(x(a.coef),y)+mark(685,y+5,'N '+a.n,'end')})
     note='N 为观测行数。分组差异检验见下表。'
   }else{
     return ''
   }
 }
 return '<figure class="econ-fig"><figcaption>'+esc(cap)+'</figcaption><svg role="img" aria-label="'+esc(cap)+'" viewBox="0 0 700 '+h+'">'+g+'</svg><small>'+note+'</small></figure>'
}
function supportGrid(p){
 if(!p.grid?.length)return ''
 const rows=p.grid.map(a=>'<tr>'+[a.g,a.t,a.base,a.n,a.controls,a.delta==null?'NA':(a.delta>0?'+':'')+num(a.delta),a.peer,a.peer_unknown,a.interview,a.environment?'不同':'—'].map(z=>'<td>'+esc(z)+'</td>').join('')+'</tr>').join('')
 return '<details class="support34"><summary>逐格支持域 · '+p.grid.length+' 个队列与轮次组合</summary><p>逐格成对描述，含小队列。只比较尚未或从未获知者，差值不能识别因果。NA 表示缺少比较。环境不同仅作同期风险提示。</p><div style="overflow:auto"><table><thead><tr>'+['G','轮次','基期','获知组','可比对照','描述差值','同伴接触','同伴未知','访谈','环境'].map(k=>'<th>'+k+'</th>').join('')+'</tr></thead><tbody>'+rows+'</tbody></table></div></details>'
}
export function mechanismFigure(ev){
 if(!ev?.series.length)return ''
 const a=ev.series[0],b=ev.series.at(-1),peak=Math.max(...a.distribution,...b.distribution,1)
 const bars=a.distribution.map((n,i)=>{
   const rect=(x,v,c)=>'<rect x="'+x+'" width="31" y="'+(176-v*130/peak)+'" height="'+v*130/peak+'" fill="'+c+'"/><text x="'+(x+15)+'" y="'+(169-v*130/peak)+'" text-anchor="middle">'+v+'</text>'
   return rect(56+i*124,n,'#a3b8c6')+rect(89+i*124,b.distribution[i],'#09665e')+'<text x="'+(88+i*124)+'" y="199" text-anchor="middle">'+(i*2000)+'–'+((i+1)*2000)+'</text>'
 }).join('')
 return '<figure data-cite="R4" tabindex="0" class="mechanism34"><figcaption>图 1　态度分布 · 蓝灰为基线，青色为 R'+b.round+'，纵轴为人数</figcaption><svg viewBox="0 0 670 218" width="100%" fill="#304841" font-size="13" role="img" aria-label="态度分布前后对比">'+bars+'</svg><small>按 2,000 基点左闭右开分组，末组含上界。全体有效模拟态度，含尚未阅知者。已阅知者圈内方差 '+num(b.within)+'，圈间方差 '+num(b.between)+'（基点²）。</small></figure>'
}
