import {direction,label as stanceLabel} from './stance.js'
const channels={private:'私态更新',reach:'社交送达',speak:'公开表达',relay:'转发',apply:'申请办理'}
const fields={need:'需求',time_access:'时间便利',cost_sensitivity:'成本敏感度',trust_bp:'信任',digital_access:'数字便利',verify_tendency:'核实倾向',expression_threshold:'表达门槛',peer_sensitivity:'同伴敏感度',channel_fit:'渠道匹配',source_credibility:'来源可信度',threshold_tau:'个人阈值',isolation_sensitivity:'孤立敏感度',has_docs:'材料齐全',has_assistance:'有协助',is_direct_inst:'机构直投',sender_is_broker:'中介转发',has_upstream_receipt:'有上游收件',obs_completed_share:'可见办成占比',obs_oppose_share:'可见反对占比'}
const params={share:'坚定比例（分点）',against:'0 支持 · 1 反对',w:'权重',pi:'成功率',benefit:'收益',cost:'成本',value:'预期资源',ref:'参照点',lambda_bp:'损失放大倍数',learning:'学习成本',compliance:'遵从成本',psychological:'心理成本'}
const math={polarization:'Δ = 原立场方向 × 信任 × 强度 × 同向份额 × 600（分点换算）',zealot:'固定人数 = 向下取整（人口 × 比例）。固定者不参与私态更新。',threshold:'Δ = 1[q ≥ τ] · w ⊗ 同伴敏感度',spiral:'Δ = −w ⊗ (反向比例 ⊗ 孤立敏感度)',two_step:'Δ = 1[中介且有上游收件] · w ⊗ 来源可信度',net_benefit:'Δ = w × sign(成功率 ⊗ 收益 − 成本)',loss_aversion:'Δ = w ⊗ 正收益 − w ⊗ min(10000, λ ⊗ 损失)',admin_burden:'Δ = −w ⊗ (三类均值 ⊗ 成本敏感度)'}
const ops={field:'观察量',param:'参数',const:'常量',if:'若 … 则',ge:'≥',lt:'<',and:'且',or:'或',not:'非',has:'有记录',min:'较小值',max:'较大值',mulBP:'定点乘',neg:'相反数',boundedAdd:'有界加'}
const K=value=>({op:'const',value}),F=name=>({op:'field',name})
const quiet={id:'quiet',title:'高成本下谨慎发言',hypothesis:'成本敏感度高时，居民更少表达',property:'低于 7000 时增量为零',params:{},channel:'speak',expr:{op:'if',cond:{op:'ge',left:F('cost_sensitivity'),right:K(7000)},then:{op:'neg',arg:{op:'mulBP',left:F('expression_threshold'),right:K(3000)}},else:K(0)}}
function formula(x){
 if(x.op==='const')return x.value
 if(x.name)return x.op==='has'?'存在('+fields[x.name]+')':fields[x.name]||x.name
 if(x.arg)return ops[x.op]+'('+formula(x.arg)+')'
 if(x.cond)return '若 '+formula(x.cond)+' 则 '+formula(x.then)+' 否则 '+formula(x.else)
 return '('+formula(x.left)+' '+ops[x.op]+' '+formula(x.right)+')'
}
function fresh(op){return {field:F('need'),const:K(0),has:{op,name:'obs_completed_share'},param:{op,name:'w'},if:{op,cond:F('has_docs'),then:K(1000),else:K(0)},not:{op,arg:F('has_docs')},neg:{op,arg:K(100)}}[op]||{op,left:F('need'),right:K(5000)}}
let info,draft
export async function handle(ctx){
 const {a,v,y,$,main,home,W,page,config:c,api,btn,ic,esc,sel,field,num,area,submit,modal,toast,close,route,icons,disclaimer,act,draw,pick,download}=ctx
 const title=x=>home.theories[x.id]?.name_zh||x.title, ch=x=>home.theories[x.id]?.channel||x.channel
 const lib=JSON.parse(localStorage.getItem('mechanisms31')||'[]')
 const redraw=()=>handle({...ctx,a:'view'})
 if(page===4){
 const s=W.stats,n=W.nodes.length,r=W.r
 const pack=btn('panelZip','导出 Argoism 研究包','download','outline')+'<details><summary>人口构成 · '+esc(W.population.version)+'</summary><div id="societyReport">'+ctx.breakdown(W.population)+btn('saveSociety','另存社会','bookmark','outline')+'</div></details>'
 if(a==='saveSociety')return modal('另存社会',field('社会名称','label',W.policy.title,'text','required maxlength=48')+'<p>在本机保存此合成社会的引用。新建实验时可在「人口来源」中复用同一批居民。</p>'+submit('保存'),d=>{
   if(!d.label.trim())return false
   localStorage.setItem('society32/'+W.exp,d.label.trim())
   toast('已保存社会')
 })
 if(a==='panelZip'){modal('导出 Argoism 研究包','<p>虚拟实验面板。仅限授权研究。匿名调查保持隔离。</p>'+pick('截至','cut',{all:'全部已提交轮',current:'当前回看轮 · '+W.r})+pick('访谈逐字稿','iv',{none:'不含文本',all:'所选分支全部',one:'单个居民',round:'当前查看轮'})+'<label id="residentRow">访谈对象（仅单人时）'+sel('resident',Object.fromEntries(W.nodes.map(x=>[x.id,x.id+' '+x.name])))+'</label>'+pick('分支范围','path',{full:'完整祖先路径',tail:'仅分叉后'})+'<label class="line"><input type="checkbox" name="texts">另附公开讨论与开放回答</label>'+submit('下载 ZIP'),async d=>{
    const x=await fetch('/api/panel',{method:'POST',headers:{'Content-Type':'application/json','X-Lab':'31'},body:JSON.stringify({exp:W.exp,b:W.b,cutoff:d.cut==='current'?W.r:null,interview:d.iv!=='none',person:d.iv==='one'?d.resident:null,at:d.iv==='round'?W.r:null,full:d.path==='full',text:!!d.texts})})
    if(!x.ok)throw Error('导出失败，请检查历史数据完整性')
    const link=document.createElement('a');link.href=URL.createObjectURL(await x.blob());link.download='FisherLab-'+W.b+(d.cut==='current'?'-R'+W.r:'')+'.zip';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),20000)
 });const syncRes=()=>{const on=$('dialog [name=iv]').value==='one';$('#residentRow').hidden=!on;$('dialog [name=resident]').disabled=!on};$('dialog [name=iv]').onchange=syncRes;syncRes();return}
 if(!r)return draw('实验复盘',pack+'<p>尚未运行第一轮。</p>'+btn('page:1','返回推演','play','primary'))
 const report=await api('report')
 if(a==='teaching'){
 let text=['# FisherLab · 教学报告','合成社会，不能外推现实因果。','共 '+n+' 人，第 '+r+' 轮知晓 '+s.aware_n+' 人，已表达 '+s.expressed_n+' 人，已行动 '+s.completed_n+' 人。','|轮次|知晓|已表达|行动中|行动受阻|已行动|','|---|---|---|---|---|---|',...W.series.map(m=>'|'+[m.round,m.aware_n,m.expressed_n,m.applied_n,m.blocked_n,m.completed_n].join('|')+'|'),'模型决策 '+W.series.reduce((n,m)=>n+m.model_n,0)+' 次。离线规则和模型结果应分开解释。',...report.surveys.map(z=>'调查 v'+z.version+' · 第 '+z.round+' 轮邀请 '+z.estimate.counts.invited_n+' 人，回收 '+z.estimate.counts.unit_response_n+' 份。')]
 return download('FisherLab-教学报告.md',text.join('\n'))}
 if(a==='report')return download('FisherLab-'+W.b+'-R'+r+'.json',report)
 if(a==='csv'){let keys=Object.keys(W.series[0]);return download('FisherLab-R'+r+'.csv',[keys,...W.series.map(m=>keys.map(k=>m[k]))].map(x=>x.join(',')).join('\r\n'))}
 return (await import('./review.js')).render(ctx,pack)
 }
 if(!info||a==='view')info=await api('theory')
 const save=async plans=>{let x=await api('check',{plans});c.plans=plans.map(x=>({...x,version:x.version||1})).sort((a,b)=>a.id.localeCompare(b.id));c.confirmed=false;await redraw();if(x.warnings.length)toast(x.warnings.join(' '))}
 if(a==='remove')return save(c.plans.filter(x=>x.id!==v))
 if(a==='reuse')return save([...c.plans.filter(x=>x.id!==lib[v].id),lib[v]])
 if(a==='params'){
 let x=home.theories[v],values=c.plans.find(z=>z.id===v)?.params||x.default_params
 return modal(x.name_zh,'<p>'+esc(x.assumption_zh)+'</p><small>整数分点，10000 表示 1。⊗ 为乘积除以 10000 后向零取整。</small><div class="grid">'+Object.entries(values).map(([k,val])=>num(params[k]||k,k,val,k==='lambda_bp'?10000:0,k==='against'?1:k==='lambda_bp'?30000:10000)).join('')+'</div><details><summary>定义、边界与性质</summary><p>'+esc(math[v])+'</p><p>'+esc(x.boundary_zh)+'</p><p>'+esc(x.properties_zh.join('。'))+'</p><p>观测指标 · '+({private:'私态距中点、坚定比例',speak:'已表达人数',reach:'新增知晓人数',apply:'申请与办成人数',relay:'社交转发量'}[x.channel])+'。可能的反例 · '+(x.channel==='private'?'交叉接触、低信任或不发言都可能使整体分布不变。':x.channel==='apply'?'即使提高申请概率，容量饱和也可能使办成率不变。':x.channel==='reach'?'中介没有上游收件或未转发时，送达没有增量。':'意见一致或可见邻居没有表态时，表达概率不变。')+'</p><small>'+esc(x.lean_def)+'<br>'+esc(x.source_zh)+'</small></details>'+submit('应用到方案'),d=>save([...c.plans.filter(z=>z.id!==v),{id:v,params:Object.fromEntries(Object.entries(d).map(([k,val])=>[k,+val]))}]))
 }
 if(a==='proposal'){
 let z=await api('config')
 if(!z.paid||z.origin==='未配置')return toast('请先在设置中配置模型并授权')
 return modal('生成候选机制',area('hypothesis','','required maxlength=400 rows=4 placeholder=描述一个可检验的作用条件与方向')+'<small>将假设文本发送至 '+esc(z.model)+'，计入实验总额。候选仅进入编辑器，保存前须完成校验。</small>'+submit('确认付费生成一次'),async d=>{
 let out=await api('proposal',{hypothesis:d.hypothesis,confirm:true})
 close();await handle({...ctx,a:'edit',v:'candidate',candidate:{title:'候选机制',hypothesis:d.hypothesis,params:{},...out}});return false})
 }
 if(a==='edit'){
 draft=structuredClone(v==='candidate'?ctx.candidate:v==='new'?{title:'',params:{w:1000},expr:fresh('if'),channel:'apply'}:v==='quiet'?quiet:v==='service'?{...info.sample,hypothesis:'有协助时降低数字门槛的影响',property:'数字便利达到 4000 时增量为零'}:lib[v])
 draft.id='local_'+crypto.randomUUID().slice(0,8);draft.version=(draft.version||0)+1
 function editor(){
 const node=(x,path='expr')=>'<div class="tree"><div class="line">'+sel('op:'+path,ops,x.op)+(x.op==='const'?field('','val:'+path,x.value,'number','min=-10000 max=10000 required'):x.name?sel('name:'+path,x.op==='param'?Object.fromEntries(Object.keys(draft.params).map(k=>[k,k])):fields,x.name):'')+'</div>'+['cond','then','else','left','right','arg'].filter(k=>x[k]).map(k=>'<small>'+({cond:'当',then:'满足时',else:'否则',left:'左项',right:'右项',arg:'输入'})[k]+'</small>'+node(x[k],path+'.'+k)).join('')+'</div>'
 let scroll=$('dialog').scrollTop
 modal('自定义机制 · v'+draft.version,field('理论名称','title',draft.title,'text','required maxlength=50')+field('假设','hypothesis',draft.hypothesis,'text','required')+pick('作用对象与输出','channel',channels,draft.channel)+field('待检验的性质','property',draft.property,'text','required')+'<small>输入为个人可见观察量。输出为概率增量分点，10000 表示 1。性质描述供研究记录。</small><div class="grid">'+Object.entries(draft.params).map(([k,val])=>num(k,'p:'+k,val,-10000,10000)).join('')+'</div><button type="button" id="newParam">添加参数</button><p class="notice" id="math">'+esc(formula(draft.expr))+'</p>'+node(draft.expr)+'<div id="bounds"></div><div class="row"><button type="button" class="outline" id="try">边界测试</button>'+submit('保存并启用')+'</div>',async()=>{await test();localStorage.setItem('mechanisms31',JSON.stringify([draft,...lib]));await save([...c.plans.filter(x=>!x.expr||x.title!==draft.title),draft])})
 async function test(){let z=await api('check',{plans:[draft],lean:info.available});$('#bounds').textContent=(z.lean?'Lean 与 Python 一致':'仅静态检查与规则试算')+' · 输入 0 / 3999 / 4000 / 6999 / 7000 / 10000，对应增量 '+z.examples[0].join(' / ')}
 $('#try').onclick=()=>test().catch(e=>toast(e.message))
 $('#newParam').onclick=()=>{if(Object.keys(draft.params).length>=12)return toast('最多 12 个参数');draft.params['p'+(Object.keys(draft.params).length+1)]=1000;editor()}
 $('dialog form').oninput=e=>{
 let [kind,path]=e.target.name.split(':'),val=e.target.value
 if(!path)draft[kind]=val
 else if(kind==='p')draft.params[path]=+val
 else{let obj=path.split('.').reduce((x,k)=>x[k],draft)
 if(kind==='op'){if(path.split('.').length>=8&&['left','arg','cond'].some(k=>fresh(val)[k])){e.target.value=obj.op;return toast('达到深度上限')};Object.keys(obj).forEach(k=>delete obj[k]);Object.assign(obj,fresh(val));if(val==='param'){if(!Object.keys(draft.params).length)draft.params.w=1000;obj.name=Object.keys(draft.params)[0]}return editor()}
 if(kind==='val')obj.value=+val;else obj.name=val}
 $('#math').textContent=formula(draft.expr);$('#bounds').textContent=''
 }
 $('dialog').scrollTop=scroll
 }
 return editor()
 }
 if(a==='usePlan'){c.mode=v==='lean'?'formal_abm':c.mode==='hybrid'?'hybrid':'abm';return route(0)}
 if(a==='compare'){
 if(c.plans.length!==2)return toast('请在方案中恰好保留两个机制')
 return modal('四组平行社会','<p>重新生成匹配的初始社会，采用当前政策和网络类型。各组共享人口、网络与随机数。每个种子分别运行基线、仅 A、仅 B 和组合。</p>'+pick('配对种子','count',{1:'当前种子',5:'101 至 105',20:'101 至 120'},1)+num('观测轮次','rounds',W.max,1,30)+pick('运行方式','method',{abm:'透明规则',lean:'Lean 双阶段核对'},'abm')+pick('敏感性分析','scan',{'':'仅当前参数',...Object.fromEntries(Object.keys(c.plans[0].params).map(k=>[k,'A · '+(params[k]||k)+' 的下限、当前值与上限']))})+'<small>不调用模型。交互按办成率计算，预设检验正方向，原样保留负值与零值。</small>'+submit('启动四组对照'),async d=>{await api('compare',{plans:c.plans,rounds:+d.rounds,count:+d.count,scan:d.scan,lean:d.method==='lean'});close();await redraw();return false})
 }
 if(a==='stopCompare'){await api('pause');return}
 if(a==='restorePlan')return save(structuredClone(W.plans))
 let results=W?(await api('comparisons')).rows:[]
 let status=W?await api('status'):{}
 let format=x=>'<details class="sheet"><summary>'+esc(title(x.factor_a))+(x.scan?'（'+esc(params[x.scan]||x.scan)+' '+x.level+'）':'')+' × '+esc(title(x.factor_b))+'　'+x.summary.mean_interaction_pp+' 个百分点</summary><p>'+esc(JSON.stringify(x.factor_a.params))+' × '+esc(JSON.stringify(x.factor_b.params))+'</p><p>'+esc(x.label_zh)+' · '+x.rounds+' 轮 × '+x.seed_rows.length+' 种子，正 '+x.summary.positive_n+'，负 '+x.summary.negative_n+'，零 '+x.summary.zero_n+'。四分位区间 ['+x.summary.p25+', '+x.summary.p75+']。</p><small>交互 = Y11 − Y10 − Y01 + Y00。单项消融可对照 11 与 01 或 10。'+esc(x.seed_rows.find(z=>z.warnings.length)?.warnings.join(' ')||'')+'</small><div class="table"><table><tr>'+['种子','基线 %','仅 A %','仅 B %','组合 %','交互 pp'].map(t=>'<th>'+t+'</th>').join('')+'</tr>'+x.seed_rows.map(z=>'<tr>'+['seed','y00_pct','y10_pct','y01_pct','y11_pct','interaction_pp'].map(k=>'<td>'+z[k]+'</td>').join('')+'</tr>').join('')+'</table></div></details>'
 const slots='<div class="slots" role="group" aria-label="作用阶段槽位">'+Object.entries(channels).map(([k,z])=>{const active=c.plans.filter(x=>ch(x)===k).map(title).join('、');return '<div class="slot" role="region" aria-label="'+z+'：'+(active||'未选机制')+'" data-slot="'+k+'"><strong>'+z+'</strong><small>'+esc(active||'拖入对应机制')+'</small></div>'}).join('')+'</div>'
 draw('导演系统',slots+'<div class="row spread"><h2>机制方案</h2>'+btn('edit:new','自定义机制','plus','outline')+'</div><div class="sheet stack">'+(c.plans.length?c.plans.map((x,i)=>'<div class="row"><b>'+String.fromCharCode(i+65)+'　'+esc(title(x))+'</b><small>→ '+channels[ch(x)]+'　'+esc(Object.values(x.params).join(' / '))+'</small>'+btn('remove:'+x.id,'移除','minus','push')+'</div>').join(''):'<p>自然演化 · 先观察基线，或选取下方机制改变个体行为概率。</p>')+'<small>'+(home.modern?'自然模式不选卡。启用后从公告轮起，模型与规则共用确定性门槛，Lean 不评判语言。':'')+'同一通道的增量先相加，最后截断到 0–10000。其他通道可通过后续收件产生反馈。</small><div class="row">'+btn('usePlan:plain','用于新实验','arrow-right','primary')+(info.available?btn('usePlan:lean','用 Lean 核对新实验','shield-check','outline'):'')+(W?btn('restorePlan','载入当前实验方案','undo-2'):'')+'</div></div>'+(W&&!home.modern?'<div class="row spread"><small>'+esc(W.policy.title)+' · 独立对照，最多选择两项进行比较</small>'+(status.running?btn('stopCompare','停止任务','pause'):btn('compare','四组对照','git-fork','outline'))+'</div><div id="live"></div>'+results.map(format).join(''):'')+'<h2>理论库</h2><div class="grid">'+Object.values(home.theories).sort((a,b)=>Number(['spiral','two_step','polarization','zealot'].includes(b.id))-Number(['spiral','two_step','polarization','zealot'].includes(a.id))).map(x=>{const chosen=c.plans.some(z=>z.id===x.id);return '<article draggable="true" data-card="'+x.id+'" class="sheet stack'+(chosen?' selected':'')+'"><small>v1 · '+x.discipline_zh+'　/　'+channels[x.channel]+'</small><h2>'+x.name_zh+'</h2><p>'+esc(x.assumption_zh)+'</p><small>'+(home.modern?(chosen?'驱动模拟 · 公告轮起':'仅作待检验预测')+' · ':'')+esc(x.source_zh)+' · '+(info.available?'局部规则可核对':'证明未加载')+'</small>'+btn('params:'+x.id,chosen?'已选 · 修改参数':'查看与添加','sliders-horizontal','link')+'</article>'}).join('')+'</div><h2>自定义理论</h2><div class="row">'+btn('edit:service','服务台帮助','pencil','outline')+btn('edit:quiet','高成本下谨慎发言','pencil','outline')+(W?btn('proposal','由假设生成候选（计费）','sparkles','outline'):'')+'</div>'+lib.map((x,i)=>'<div class="row">'+esc(x.title)+' · v'+x.version+btn('edit:'+i,'另存版本','pencil')+btn('reuse:'+i,'启用','plus')+'</div>').join('')+'<details class="sheet"><summary>Lean 4 · '+(info.available?'构建与清单已核对':'不可用')+'</summary><p>'+esc(info.why)+'</p><small>'+esc(info.compiler)+'</small>'+info.proofs.map(z=>'<p>'+esc(z.name)+' · '+esc(z.axioms.join(', ')||'无需公理')+'</p>').join('')+'</details>')
 if(!ctx.valid())return
 for(const el of main.querySelectorAll('[data-card]'))el.ondragstart=e=>{e.dataTransfer.setData('text/plain',el.dataset.card);e.dataTransfer.effectAllowed='copy'}
 for(const slot of main.querySelectorAll('[data-slot]')){
    slot.ondragover=e=>{e.preventDefault();slot.classList.add('drop')}
    slot.ondragleave=()=>slot.classList.remove('drop')
    slot.ondrop=e=>{e.preventDefault();slot.classList.remove('drop');const id=e.dataTransfer.getData('text/plain')
       if(!Object.hasOwn(home.theories,id)||home.theories[id].channel!==slot.dataset.slot)return toast('作用阶段不匹配，未改变方案。')
       act('params',id)}
 }
 let el=$('#live')
 while(status.running&&el?.isConnected){el.textContent='已完成 '+status.done+' / '+status.total;await new Promise(resolve=>setTimeout(resolve,700));if(!el.isConnected)return;status=await api('status');if(!status.running){if(status.error)toast(status.error);return redraw()}}
}
