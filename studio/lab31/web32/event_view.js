// Both the time plot and the table are projections of the same immutable Stata receipt.
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const ok=Number.isFinite
const fmt=v=>!ok(v)?'—':v!==0&&Math.abs(v)<.0001?v.toExponential(3):v.toFixed(4)
const pv=v=>ok(v)&&v<.0001?'＜0.0001':fmt(v)
const time=k=>k>0?'+'+k:String(k).replace('-','−')
const phase=a=>a.ref?'基准 Ref':a.k<0?'事前 Pre':'事后 Post'
const ci=a=>a.interval?'['+fmt(a.lo)+', '+fmt(a.hi)+']':'—'

export function eventTable(d,p={}){
 const pts=[]
 for(const a of d.rows||[]){
   const m=/^(Tm|Tp|evt)(\d+)$/.exec(a.term)
   if(!m||m[1]==='evt'&&!Number.isInteger(p.at))continue
   const k=m[1]==='evt'?+m[2]-p.at:m[1]==='Tm'?-m[2]:+m[2]
   const valid=!a.rc&&ok(a.coef),ref=k===-1&&valid&&a.coef===0&&a.se==null
   pts.push({...a,k,ref,valid,interval:valid&&!ref&&ok(a.lo)&&ok(a.hi)&&a.hi>=a.lo})
 }
 if(p.at>0&&pts.some(a=>a.valid&&a.term.startsWith('evt'))&&!pts.some(a=>a.k===-1))
   pts.push({k:-1,ref:true,valid:true,coef:0,term:'—'})
 pts.sort((a,b)=>a.k-b.k)
 const head=['阶段','相对期','原项','估计值','标准误','95% 置信区间','p 值','N']
 const rows=pts.map(a=>[phase(a),time(a.k),a.term,a.valid?fmt(a.coef):'不可估计',
   a.valid&&!a.ref?fmt(a.se):'—',ci(a),a.valid&&!a.ref?pv(a.p):'—',ok(a.n)?a.n:'—'])
 return {head,rows,pts}
}

export function eventPlot(pts,pre=false){
 const values=pts.filter(a=>a.valid)
 if(!values.some(a=>!a.ref))return ''
 const min=Math.min(0,pts[0].k),max=pre?-1:Math.max(0,pts.at(-1).k),length=max-min+1
 const lim=values.flatMap(a=>a.interval?[a.coef,a.lo,a.hi]:[a.coef])
 const low=Math.min(0,...lim),high=Math.max(0,...lim)
 const base=(high-low||1)/4,unit=10**Math.floor(Math.log10(base))
 const tick=unit*[1,2,2.5,5,10].find(v=>v>=base/unit)
 const first=Math.floor(low/tick),last=Math.ceil(high/tick)
 const x=k=>78+(k-min+.5)*722/length,y=v=>269-(v/tick-first)*218/(last-first||1)
 const cut=x(-.5),stride=Math.max(1,Math.ceil(length/18))
 const line=(a,b,c,d,color,more='')=>`<line x1="${a}" y1="${b}" x2="${c}" y2="${d}" stroke="${color}" ${more}/>`
 const label=(a,b,v,style='')=>`<text x="${a}" y="${b}" ${style}>${esc(v)}</text>`
 let g=`<rect x="78" y="35" width="${cut-78}" height="250" fill="#edf6f4"/>`
 for(let i=first;i<=last;i++){
   const v=i*tick
   g+=line(78,y(v),800,y(v),i?'#d6e2df':'#64847e',i?'':'stroke-dasharray="5 4"')+label(68,y(v)+5,+v.toPrecision(5),'text-anchor="end"')
 }
 if(cut-78>90)g+=label((78+cut)/2,22,'事前 Pre')
 if(800-cut>95)g+=label((800+cut)/2,22,'事后 Post')
 g+=line(cut,35,cut,285,'#ae6638','stroke-dasharray="4 4"')+line(78,285,800,285,'#66837e')
 for(let k=Math.ceil(min/stride)*stride;k<=max;k+=stride)g+=label(x(k),306,time(k))
 const path=values.map((a,i)=>(i&&a.k===values[i-1].k+1?'L':'M')+x(a.k)+' '+y(a.coef)).join(' ')
 g+=`<path d="${path}" fill="none" stroke="#086860" stroke-width="2.3"/>`
 for(const a of values){
   const cx=x(a.k),cy=y(a.coef),color=a.k<0?'#33635f':'#006e62'
   const note=`${phase(a)} · t = ${time(a.k)}　估计值 ${fmt(a.coef)}`+(a.ref?'（归一化）':`　SE ${fmt(a.se)}　95% CI ${ci(a)}　p ${pv(a.p)}　N ${ok(a.n)?a.n:'—'}`)
   g+=`<g tabindex="0" role="button" data-period="${a.k}" aria-label="${esc(note)}"><title>${esc(note)}</title>`
   if(a.interval){
     g+=line(cx,y(a.lo),cx,y(a.hi),color,'stroke-width="1.5"')
     for(const v of [a.lo,a.hi])g+=line(cx-5,y(v),cx+5,y(v),color,'stroke-width="1.5"')
   }
   g+=`<circle cx="${cx}" cy="${cy}" r="5" fill="${a.ref?'white':color}" stroke="${color}" stroke-width="2"/><circle cx="${cx}" cy="${cy}" r="12" fill="transparent"/></g>`
 }
 return `<svg viewBox="0 0 820 320" xmlns="http://www.w3.org/2000/svg" role="group" aria-label="事件研究折线及逐点 95% 置信区间" text-anchor="middle" font-size="14" font-family="Cambria, Microsoft YaHei, serif" fill="#294843">${g}</svg>`
}

export function eventView(rec,p){
 const d=rec.data,{head,rows,pts}=eventTable(d,p)
 if(!pts.length)return ''
 const svg=eventPlot(pts)
 const tests=(d.tests||[]).filter(t=>['cohort_pre','pre_F'].includes(t.test))
 const joint=tests.map(t=>{
   const name=t.test==='pre_F'?'事前联合 F 检验':'队列事前联合 χ² 检验'
   if(t.rc||!ok(t.p))return name+'没有有效 p 值，无法判断。'
   return name+(ok(t.stat)?'　统计量 '+fmt(t.stat):'')+(ok(t.df)?'　df '+t.df:'')+
     '　p '+(t.p<.0001?'':'= ')+pv(t.p)+(t.p<.05?'。在 5% 水平下拒绝事前系数联合为零，需关注事前偏离。':'。在 5% 水平下未拒绝事前系数联合为零。')
 }).join(' ')||'回执未提供事前联合检验，无法判断。'
 const earlier=pts.filter(a=>a.k<0)
 const inset=earlier.filter(a=>a.valid&&!a.ref).length>=2&&pts.some(a=>a.k>=0)?eventPlot(earlier,true):''
 const axis=pts.some(a=>a.term.startsWith('evt'))?'原分派干预当轮':'本人首次获知当轮'
 const body=rows.map((row,i)=>`<tr data-period="${pts[i].k}" tabindex="0" class="${pts[i].ref?'ref':pts[i].k===0?'onset':''}">${row.map(v=>'<td>'+esc(v)+'</td>').join('')}</tr>`).join('')
 return `<section class="event-study" id="er-event"><div class="es-heading"><h4>事件研究与平行趋势检验</h4><button class="cite-chip no-print" data-cite="${esc(rec.receipt_id)}">核对 ${esc(rec.receipt_id)}</button></div>
 <p class="es-test">${esc(joint)} ${tests.some(t=>!t.rc&&ok(t.p)&&t.p>=.05)?'不显著不能证明平行趋势成立。':'逐期检验不能替代联合检验。'}</p>
 ${inset?'<div class="es-tools no-print"><button type="button" aria-pressed="false" class="outline">放大事前趋势</button><small>仅调整图中期次与纵轴，不改变估计</small></div>':''}
 ${svg?`<figure><div class="es-plot">${svg}</div><figcaption>图 2　相对冲击期的动态估计</figcaption></figure>`:'<p>没有可绘制的逐期估计。</p>'}
 <p class="es-note">0 为${axis}。${pts.some(a=>a.ref)?'空心点为归一化基准期。':''}竖线表示逐点 95% 置信区间。仅连接相邻可估计期。</p>
 <div role="status" aria-live="polite" class="es-readout no-print" hidden></div>
 ${inset?`<template class="es-inset">${inset}</template>`:''}
 <div class="es-grid"><table><caption>表 2b　事前与事后各期估计</caption><thead><tr>${head.map(v=>'<th scope="col">'+v+'</th>').join('')}</tr></thead><tbody>${body}</tbody></table></div></section>`
}

export function wireEvents(root){
 for(const section of root.querySelectorAll('.event-study')){
   section.classList.add('interactive')
   const zoomPoints=section.querySelector('.es-inset')?.content.querySelectorAll('g[data-period]')||[]
   const items=[...section.querySelectorAll('[data-period]'),...zoomPoints]
   const out=section.querySelector('.es-readout')
   const toggle=section.querySelector('.es-tools button')
   const main=section.querySelector('figure .es-plot'),inset=section.querySelector('.es-inset')
   if(toggle)toggle.onclick=()=>{
     const zoom=toggle.getAttribute('aria-pressed')==='false'
     const other=inset.content.firstElementChild
     inset.content.appendChild(main.firstElementChild)
     main.appendChild(other)
     section.querySelector('figcaption').textContent=zoom?'事前趋势局部放大 · 独立纵轴':'图 2　相对冲击期的动态估计'
     toggle.setAttribute('aria-pressed',String(zoom))
     toggle.textContent=zoom?'返回全部期次':'放大事前趋势'
     toggle.nextElementSibling.textContent=zoom?'仅显示事前期，纵轴已放大。下表仍列全部期次。':'仅调整图中期次与纵轴，不改变估计'
     const display=main
     const target=display.querySelector('g[data-period="0"]')||display.querySelector('g')
     if(target)activate(target)
   }
   const activate=el=>{
     const k=el.dataset.period
     const point=items.find(a=>a.tagName==='g'&&a.dataset.period===k)
     items.forEach(a=>a.classList.toggle('selected',a.dataset.period===k))
     out.hidden=false
     out.textContent=point?.getAttribute('aria-label')||'t = '+time(Number(k))+'　不可估计'
   }
   for(const el of items){
     el.onpointerenter=el.onfocus=el.onclick=()=>activate(el)
     el.onkeydown=e=>{
       const group=items.filter(a=>a.tagName===el.tagName&&a.isConnected)
       if(['ArrowRight','ArrowDown','ArrowLeft','ArrowUp'].includes(e.key)){
         e.preventDefault()
         group[group.indexOf(el)+(['ArrowLeft','ArrowUp'].includes(e.key)?-1:1)]?.focus()
       }else if(e.key==='Enter'||e.key===' '){
         e.preventDefault()
         if(Number(el.dataset.period)>=0&&inset&&toggle.getAttribute('aria-pressed')==='true')toggle.click()
         items.find(a=>a.tagName!==el.tagName&&a.dataset.period===el.dataset.period&&a.isConnected)?.focus()
       }
     }
   }
   const first=items.find(a=>a.dataset.period==='0')||items[0]
   if(first)activate(first)
 }
}
