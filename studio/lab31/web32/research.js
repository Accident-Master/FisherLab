import {suggestedMixed,chooseParticipation,trialParticipation,applyMixPreset,mixPresetSlots} from './participation.js'
let state,sv,design,draft,preview,step=0,activeKey='',issue,question,weighted=false,pendingSample=0
const pct=x=>x==null?'—':(x*100).toFixed(1)+'%'
const serviceId=x=>x?.preset==='glm_flash'||x?.rates?.version==='bigmodel-free-glm-4.7-flash-reviewed-2026-12-30'?'glm_flash':x?.vendor
const money=n=>'¥'+(n/1e6).toFixed(n<10000?6:4)
const windowName=t=>t==='peak'?'高峰':t==='offpeak'?'空闲':'保守估计'
const check=(k,t,on=false)=>'<label class="line"><input name="'+k+'" type="checkbox" '+(on?'checked':'')+'>'+t+'</label>'
const types={single:'单选',multi:'多选',likert5:'五级量表',number:'数值',open_text:'开放题'}
const bindings={none:'自由回答',fact_aware:'是否知晓',fact_completed:'办理状态',attitude_support:'支持程度',blocked_reason:'未办原因',open_feedback:'开放反馈'}
export function download(name,obj){
 let a=document.createElement('a');a.download=name;a.href=URL.createObjectURL(new Blob([typeof obj==='string'?obj:JSON.stringify(obj,null,2)],{type:'application/octet-stream'}));a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000)
}
export async function handle(ctx){
 const {a,v,y,$,main,home,W,page,config:c,api,btn,ic,esc,sel,field,num,area,submit,modal,toast,close,route,icons,create,bar,structure,disclaimer,act}=ctx
 const pick=(t,k,o,val)=>'<label>'+t+sel(k,o,val)+'</label>'
 const draw=(title,html)=>{if(!ctx.valid())return;main.innerHTML='<section class="workspace enter"><h1>'+title+'</h1><div class="stack">'+html+'</div></section>';icons()}
 const again=()=>handle({...ctx,a:'view'})
 if(a==='mode'){
 const curPreset=c.mode==='abm'?'abm':c.limit===c.n?'full':(c.mix_preset==='leaders'||c.mix_preset==='balanced')?c.mix_preset:'balanced'
 const curMethod=c.mode==='hybrid'?c.limit===c.n?'all':'mixed':'abm'
 const regimes=home.network_regimes||{community:{id:'community',label_zh:'线下社群型（邓巴约束）',desc_zh:'出度绝对上限150'}}
 const regCfg=typeof c.network_regime==='object'?c.network_regime:{id:c.network_regime||'community'}
 const kOutHint=id=>id==='community'?(c.n<=100?Math.min(c.n-1,Math.min(30,Math.max(8,Math.round(.25*c.n)))):Math.min(c.n-1,150,Math.max(30,Math.round(50+(c.n-100)*100/900)))):id==='social_media'?Math.min(c.n-1,Math.max(6,Math.round(4*Math.sqrt(c.n)))):Math.min(c.n-1,Math.max(6,Math.round(c.n*(.60-.30*Math.min(1,Math.max(0,c.n-100)/900)))))
 const cards=[['abm','离线规则','零费用','全部居民按规则与有界信任演化，适合教学试跑。'],['leaders','核心领袖','省钱推荐','约 '+mixPresetSlots('leaders',c.n)+' 人由 AI 扮演（优先领袖与桥梁），其余公式+过滤。'],['balanced','均衡混合','科研推荐','约 '+mixPresetSlots('balanced',c.n)+' 人由 AI 扮演（核心50/动态30/轮换20）。'],['full','全员 AI','高保真','全部 '+c.n+' 人每轮由 AI 决策，建议小规模深度实验。']]
 modal("运行方式与网络体制",
  '<div class="mode-cards">'+cards.map(([id,t,b,desc])=>'<label class="mode-card'+(curPreset===id?' active':'')+'"><input type="radio" name="mix_preset" value="'+id+'" '+(curPreset===id?'checked':'')+'><div><strong>'+t+'</strong><span class="badge">'+b+'</span></div><small>'+desc+'</small></label>').join('')+'</div>'+
  (home.modern?'<label>网络体制（有向出度/入度约束）'+sel('regime_id',Object.fromEntries(Object.entries(regimes).map(([k,o])=>[k,o.label_zh])),regCfg.id||'community')+'</label><small id="regSummary"></small>':'')+
  '<details class="permissions" id="advMode"><summary>高级参数（人数、配额、度上限、过滤与容错）</summary><div class="stack">'+
  pick("底层参与方式","method",{abm:"离线规则 · 零费用",all:"全员模型",mixed:"部分模型"},curMethod)+
  '<div id="mixed" class="stack">'+num("每轮模型决策人数","limit",suggestedMixed(c),1,c.n-1)+(home.modern?'<div class="grid">'+["固定核心 %","动态补充 %","随机轮换 %"].map((v,i)=>num(v,"mix"+i,(c.split||[50,30,20])[i],0,100)).join("")+'</div>':pick("调度","strategy",{rotate:'均衡轮换',core:'核心居民优先',community:'社区轮换'},c.strategy))+'<small id="ratio"></small></div>'+
  (home.modern?'<div class="grid">'+field('影响出度上限 k_out','k_out_max',regCfg.k_out_max??kOutHint(regCfg.id||'community'),'number','min=1 max='+(c.n-1))+field('AI 感知入度上限 k_in','k_in_max',regCfg.k_in_max??Math.min(20,Math.max(1,Math.min(c.n-1,regimes[regCfg.id||'community']?.k_in_default||10))),'number','min=1 max=20')+field('权重稀释 α（0–1）','alpha_val',((regCfg.alpha_bp??regimes[regCfg.id||'community']?.alpha_bp??10000)/10000).toFixed(2),'number','min=0 max=1 step=0.05')+field('有界信任窗口 ε（分点）','epsilon_bp',regCfg.epsilon_bp??regimes[regCfg.id||'community']?.epsilon_bp??3000,'number','min=0 max=10000')+'</div>'+check('allow_reject','开启排斥阈值（差距过大触发温和逆反）',regCfg.allow_reject??regimes[regCfg.id||'community']?.allow_reject??false):'')+
  pick('技术失败策略 · 创建后锁定','failure',{strict:'严格 · 全部验证后提交',rule_fallback:'仅明确拒绝或校验失败后用规则补齐'},c.failure)+
  '</div></details>'+
  '<p class="notice">混合模式默认开启有界信任过滤与拉塔内权重稀释，防止大出度节点瞬间带偏全网。</p>'+submit("确定"),
  d=>{
    const preset=d.mix_preset||curPreset
    if(home.modern&&d.method==="mixed"){let mix=[0,1,2].map(i=>+d["mix"+i]);if(mix.reduce((a,b)=>a+b,0)!==100){toast("三类名额比例之和须为100%");return false}c.split=mix}
    if(d.method&&!chooseParticipation(c,d.method,Number(d.limit))){toast('部分模型每轮须选 1 到 '+(c.n-1)+' 人；全员参与请选全员模型。');return false}
    c.mix_preset=d.method==='abm'?'abm':d.method==='all'?'full':preset
    if(home.modern){
      const rid=d.regime_id||'community'
      const kOutMax=Math.min(rid==='community'?150:c.n-1,Math.max(1,Number(d.k_out_max)||kOutHint(rid)))
      const kInHi=Math.min(20,Math.max(1,c.n-1)),kInLo=Math.min(5,kInHi)
      const kInMax=Math.min(kInHi,Math.max(kInLo,Number(d.k_in_max)||10))
      const eps=Math.min(10000,Math.max(0,Number(d.epsilon_bp??3000)))
      c.network_regime={id:rid,k_out_max:kOutMax,k_in_max:kInMax,alpha_bp:Math.round(Math.min(1,Math.max(0,Number(d.alpha_val??1)))*10000),epsilon_bp:eps,reject_bp:Math.max(eps,Math.min(10000,regimes[rid]?.reject_bp??6500)),bounded_confidence:true,allow_reject:!!d.allow_reject}
    }
    c.failure=d.failure;c.strategy=d.strategy;bar()
  })
 const sync=()=>{
   const on=$('[name=method]').value==='mixed',el=$('[name=limit]')
   $('#mixed').hidden=!on;el.disabled=!on
   $('#ratio').textContent='每轮 '+el.value+' 人使用模型，'+(c.n-Number(el.value))+' 人使用规则（模型占 '+pct(Number(el.value)/c.n)+'）'
   document.querySelectorAll('.mode-card').forEach(lb=>lb.classList.toggle('active',lb.querySelector('input').checked))
   if(home.modern&&$('#regSummary')){
     const rid=$('[name=regime_id]').value
     $('#regSummary').textContent=(regimes[rid]?.desc_zh||'')+' 当前 N='+c.n+'：k_out≤'+$('[name=k_out_max]').value+'，AI 入度≤'+$('[name=k_in_max]').value+'，α='+$('[name=alpha_val]').value
   }
 }
 $('dialog form').querySelectorAll('input[name=mix_preset]').forEach(rd=>rd.onchange=()=>{
   const p=rd.value
   $('[name=method]').value=p==='abm'?'abm':p==='full'?'all':'mixed'
   if(p==='leaders'||p==='balanced'){
     $('[name=limit]').value=mixPresetSlots(p,c.n)
     if(home.modern){const sp=p==='leaders'?[70,20,10]:[50,30,20];sp.forEach((v,i)=>$('[name=mix'+i+']').value=v)}
   }
   sync()
 })
 if(home.modern&&$('[name=regime_id]'))$('[name=regime_id]').onchange=()=>{
   const rid=$('[name=regime_id]').value,r=regimes[rid]||{}
   $('[name=k_out_max]').value=kOutHint(rid)
   $('[name=k_in_max]').value=Math.min(20,Math.max(1,Math.min(c.n-1,r.k_in_default||10)))
   $('[name=alpha_val]').value=((r.alpha_bp??10000)/10000).toFixed(2)
   $('[name=epsilon_bp]').value=r.epsilon_bp??3000
   $('[name=allow_reject]').checked=!!r.allow_reject
   sync()
 }
 $('dialog form').oninput=sync;sync();return
 }
 const scoped=W&&page!==0?{}:{exp:''}
 const payload=d=>({...d,...scoped,key:d.key.trim(),exception:!!d.exception,interview_flash:!!d.interview_flash,free_confirmed:!!d.free_confirmed,local:!!d.local,switch:!!d.switch,memory:!!d.memory,sources:!!d.sources,paid:!!d.paid,budget:{max_cost_micro_cny:Math.round(+d.cash*1e6)}})
 async function saveSettings(d){
   const out=await api('config',payload(d))
   if(!home.configured&&out.origin!=='未配置'&&c.mode==='abm'&&!c.plans.length){c.confirmed=false}
   home.configured=out.origin!=='未配置'
   close()
   if(page===0)route(0);else if(page===2)again()
   return out
 }
 if(a==='settings'){
   const z=await api('config',scoped),b=z.budget||{},back=v==='review'
   const ready=z.origin!=='未配置',bound=z.bound,old=serviceId(z)||serviceId(bound)||'deepseek',rates=z.rates||bound?.rates||{}
   if(!z.model&&bound)Object.assign(z,{model:bound.model,endpoint:bound.endpoint})
   const names={qwen:'千问 · 百炼北京',deepseek:'DeepSeek 官方',glm_flash:'智谱 GLM-4.7-Flash（官方免费版）',openai:'OpenAI 官方',compatible:'OpenAI 兼容服务'}
   modal("模型与预算",'<section class="modelSetup">'+
     (home.qa?'<small>测试环境禁止外发</small>':'')+
     '<div class="grid">'+pick('服务商','vendor',names,old)+'<div id="modelId"></div></div>'+
     '<div id="target"></div><small id="host"></small>'+
     '<label>API Key · '+esc(z.origin)+'<input name="key" type="password" autocomplete="off" placeholder="'+(ready?'同一目标可留空保留凭证':'仅在服务端会话内存中保留')+'"></label>'+
     field('本次实验最高花费 ¥','cash',(b.max_cost_micro_cny??1000000)/1e6,'number','min=0 step=0.000001 required')+
     '<small>跨分支共享，推演和访谈一起计费。填 0 可停用付费调用。</small>'+
     '<div id="switchModel">'+check('switch','确认切换服务、模型或价格，仅用于尚未发送的任务')+'</div>'+
     check('paid','允许按预算调用模型，发送虚拟居民画像及当轮收件',z.paid)+

     (z.resumeScope?'<small>续跑需与原实验一致 · '+esc(bound.model)+' · 历史记忆'+(z.resumeScope.memory?'开启':'关闭')+' · 授权资料'+(z.resumeScope.sources?'开启':'关闭')+'</small>':'')+
     '<details class="permissions"'+(z.resumeScope?' open':'')+'><summary>可选数据 · 历史记忆与资料</summary><div class="stack">'+
     check('memory','允许发送本人的历史记忆与访谈上下文',z.memory)+check('sources','允许发送已送达的授权资料片段（需开启历史记忆）',z.sources)+'</div></details>'+
     '</section><div class="modelActions">'+submit(back?'保存并返回确认页':'保存设置')+'<div class="row spread">'+btn('checkConfig','本地检查','','link')+btn('probe','测试连接（需确认）','plug','link')+(ready?btn('clearKey','清除凭证'):'')+'</div></div>',async d=>{
      if(!d.key.trim()&&!ready){toast('请先粘贴 API Key');return false}
      if(back&&!d.paid){toast('请先勾选允许按预算调用模型，或关闭窗口选择离线规则。');return false}
      const out=await saveSettings(d)
      if(back){await act('estimate');return false}
      if(page===1&&W&&out.paid){
        if(ctx.valid())await ctx.watch()
        toast('设置已保存 · 可继续当前实验')
      }else toast(out.paid?'已保存 · 点击“开始模拟”查看费用':'已保存 · 尚未授权计费')
    })
   const vendor=$('[name=vendor]'),key=$('dialog [name=key]')
   const show=()=>{
     const k=vendor.value,qw=k==='qwen',ds=k==='deepseek',glm=k==='glm_flash',custom=k==='compatible',reuse=k===old
     const rate=(t,n,v)=>field(t,n,v??'','number','min=0.000001 step=any required')
     key.value='';key.required=!ready||!reuse
     $('#modelId').innerHTML=qw?pick('模型','model',{'qwen3.7-flash':'Qwen3.7-Flash','qwen-flash-character':'Qwen-Flash-Character'},z.model):glm?field('固定模型 ID','model','glm-4.7-flash','text','readonly'):ds?pick('模型','model',{'deepseek-flash':'DeepSeek Flash','deepseek-v4-pro':'DeepSeek V4 Pro'},z.model):field('模型 ID','model',reuse?z.model:'','text','required')
     $('#target').innerHTML=(custom?field('接口地址','endpoint',reuse?z.endpoint:'','url','placeholder="https://host/v1" required')+check('local','允许 HTTP 连接本机回环服务',reuse&&z.local):'')+
       (qw?'<small style="overflow-wrap:anywhere">https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions</small><div id="qrate" class="stack" style="gap:8px"></div>':glm?'<small><a href="https://docs.bigmodel.cn/cn/guide/models/free/glm-4.7-flash" target="_blank" rel="noopener noreferrer">智谱官方免费目录</a> · 仅固定免费型号；以平台当期规则为准。</small>'+check('free_confirmed','我已核对该型号当前免费，不替换为付费模型'):ds?'':'<details class="permissions" '+(!reuse?'open':'')+'><summary>确认单价 · 每百万 token</summary><small>仅支持 Chat Completions 与 JSON 对象。按最高适用单价填写，不扣缓存优惠。</small><div class="grid">'+pick('币种','currency',{CNY:'人民币',USD:'美元'},rates.currency)+rate('1 美元折合人民币','fx',reuse?rates.fx:1)+rate('输入','price_in',reuse?rates.price_in:'')+rate('输出','price_out',reuse?rates.price_out:'')+'</div></details>')
     const host=()=>{
        let url=$('[name=endpoint]')?.value||''
        let dest=qw?'dashscope.aliyuncs.com':glm?'open.bigmodel.cn':ds?'api.deepseek.com':custom?'地址待填写':'api.openai.com'
        if(custom)try{dest=new URL(url).host}catch{}
        $('#host').textContent='请求目标 · '+dest
        const change=!reuse||custom&&url!==z.endpoint
        key.required=change||!ready
        key.placeholder=key.required?'请粘贴此目标专用凭证':'留空保留当前凭证'
        const basis=bound||z
     const changed=()=>{const r=basis.rates||{}
       $('#switchModel').hidden=!basis.model||!(k!==serviceId(basis)||$('[name=model]').value!==basis.model||custom&&url!==basis.endpoint||!ds&&['price_in','price_out','fx','currency'].some(k=>{const el=$('[name='+k+']');return el&&!el.disabled&&String(r[k])!==el.value}))
     }
     $('dialog form').oninput=changed;changed()
        const fx=$('[name=fx]')
        if(fx){fx.disabled=$('[name=currency]').value!=='USD';fx.closest('label').hidden=fx.disabled}
     }
     if(custom)$('[name=endpoint]').oninput=()=>{key.value='';host()}
     if(qw){
        const refresh=()=>{const char=$('[name=model]').value==='qwen-flash-character'
          $('#qrate').innerHTML='<small>北京原价 · 元 / 百万输入及输出 token · 2026-12-30<br>'+(char?'0.25 / 1.50 · 上下文 8192（输入 ≤ 8000）· 原生非思考，JSON 本地校验':'≤32K 0.20 / 0.80 · ≤256K 0.60 / 2.40 · 以上 1.20 / 4.80 · 上下文 100 万 · 按单次输入整单定价')+'</small>'+(char?check('interview_flash','授权深访单用北京 Qwen3.7-Flash 开思考，共用金额与外发范围（≤32K 输入 0.2 / 输出 0.8）',z.interview_flash)+check('exception','未选专用模型时，接受本次会话非思考访谈',z.exception):'')
        }
        $('[name=model]').onchange=refresh;refresh()
     }
     if(!ds&&!qw&&!glm)$('#target').insertAdjacentHTML('beforeend',check('exception','思考能力未核实，允许按厂商默认模式调用（含访谈）',reuse&&z.exception))
     $('#target').insertAdjacentHTML('beforeend','<small>群体模拟关思考 · 深访开思考 · 分析稿开最高档思考（例外见上） · 短暂拒绝最多重试两次，计入总预算。深度分析报告专家模型可在「实验复盘 → 专家模型设置」中单独指定（默认 DeepSeek Flash max）。</small>')
     if(!ds&&!glm&&!qw)$('[name=currency]').onchange=()=>{$('[name=fx]').value='';host()}
     host()
   }
   vendor.onchange=show;show()
   return
 }
 if(a==='checkConfig'){
   const form=$('dialog form')
   if(form.reportValidity()){
     const z=await api('config',{...payload(Object.fromEntries(new FormData(form))),checkOnly:true})
     toast('本地配置有效 · '+z.host+'，未联网验证')
   }return
 }
 if(a==='clearKey'){await api('config',{clear:true});home.configured=false;close();if(!page){c.mode='abm';route(0)}return toast('已清除会话凭证并停用环境凭证')}
 if(a==='probe'){
   const form=$('dialog form')
   if(!form.reportValidity())return
   const d=Object.fromEntries(new FormData(form))
   if(!d.paid)return toast('请先允许发送模型请求，尚未发送。')
   if(!d.key.trim()&&!home.configured)return toast('请先填写 API Key。')
   const z=await saveSettings(d)
   modal("确认发送一次合成测试",'<p>'+esc(z.host)+' · '+esc(z.model)+'，仅发送虚构活动通知。</p><p>本次预留 '+money(z.probe_hold)+'，使用独立探针额度，累计上限 '+money(z.budget.max_cost_micro_cny)+'。按返回用量估算。</p>'+submit(z.preset==='glm_flash'?'确认测试免费模型':'确认付费测试'),async()=>{
     const x=await api('probe',{confirm:true,exp:''})
     modal(x.actual_model===z.model?'连接成功':'返回的模型与设置不一致','<p class="notice">'+esc(x.actual_model)+' · '+windowName(x.tariff)+'估算 '+money(x.actual_micro_cny)+'</p><p>输入 '+x.input_tokens+'，其中缓存命中 '+(x.cache_hit_tokens??'未知')+'。输出 '+x.output_tokens+' token。</p>'+submit('完成'))
     return false
   });return
 }
 if(a==='smallRun'){
    trialParticipation(c);c.rounds=3;c.at=undefined;c.reach=80;bar()
    return act('estimate')
 }
 if(a==='estimate'){
   const z=await api('config',scoped)
   if(!z.paid||z.origin==='未配置')return act('settings','review')
   const f=await api('forecast',scoped),b=z.budget,n=c.rounds*c.limit
   const price=n*f[f.window],money2=u=>'¥'+(u/1e6).toFixed(u<100000?4:2)
   const free=z.preset==='glm_flash',haveBudget=free||b.max_cost_micro_cny>0
   const label=free?'确认使用智谱免费模型并开始':'确认并开始模拟（计费）'
   const access='发送虚拟居民画像及当轮收件'+(z.memory?'、本人历史记忆':'')+(z.memory&&z.sources?'、已送达的授权资料':'')+'。'
   const warning=!haveBudget?'金额上限为零，请先设置预算。':price>b.max_cost_micro_cny?'预计费用超过预算，可能在中途暂停。':''
   const count=c.limit===c.n?'全员参与':'每轮 '+c.limit+' 人使用模型'
   const small=n>15&&!c.population.startsWith("saved-")?btn('smallRun','试跑 5 人 × 3 轮（触达 80%）','users','link'):''
   const expl='<details class="math"><summary>费用怎么算？</summary><p>'+esc(f.basis)+'。每次约 '+f.input+' 输入（含 '+f.hits+' 缓存命中）、'+f.output+' 输出 token。</p>'+
      '<p>约 '+money(n*f.offpeak)+' 至 '+money(n*f.no_cache)+'。按输入和输出保守预留，结算后释放余额。以服务商账单为准。</p></details>'
   modal('开始模拟','<section class="modelReview" data-run-model>'+
     '<div class="runHeading"><strong>'+c.n+' 人 × '+c.rounds+' 轮</strong><span>'+count+'</span></div>'+
     '<p>'+esc(z.host+' · '+z.model)+' · '+n+' 次决策 · 首轮触达 '+c.reach+'%</p>'+
     '<div class="runQuote"><div><small>预计费用 · '+(free?'智谱目录当前免费':z.vendor==='deepseek'?windowName(f.window)+'时段':z.vendor==='qwen'?'百炼北京原价':'手动报价')+'</small><strong>'+money2(price)+'</strong></div><div><small>预算上限</small><strong>'+money2(b.max_cost_micro_cny)+'</strong></div></div>'+
     (warning?'<p class="runWarn">'+warning+'</p>':'')+
     '<p>确认后立即从第 1 轮开始，连续推演 '+c.rounds+' 轮。可随时暂停，额度不足时自动停止发送。</p>'+
     '<small>'+access+'</small>'+expl+'</section><div class="modelActions">'+
     (haveBudget?submit(label):btn('settings:review','设置预算','settings-2','primary'))+
     '<div class="row spread">'+(haveBudget?btn('settings:review','调整设置','settings-2','link'):'')+btn('createOnly','仅创建，暂不运行')+'</div></div>'+
     (small?'<div class="trySmall">'+small+'</div>':''),async()=>{
       if(!haveBudget)return false
       const screen=$('dialog[open] [data-run-model]')
       const now=await api('config',scoped)
       if(!ctx.valid()||!screen||screen!==$('dialog[open] [data-run-model]'))return false
       if(JSON.stringify(now)!==JSON.stringify(z)){await act('estimate');return false}
       close();c.confirmed=true
       try{await create(true)}finally{c.confirmed=false}
     })
   return
 }
 if(a==='usage'){
   let {budget:b,jobs,cache_hits}=await api('usage')
   const lines=jobs.map(x=>'<p>'+esc(x.branch_id)+' · 第 '+x.round+' 轮 · '+esc(x.person_id||(x.task_kind==='survey'?'受访者':'探针'))+' · '+esc(x.task_kind)+' · '+esc((x.vendor||x.origin)+' · '+x.model+' → '+(x.actual_model||'未知'))+'<br>'+esc(x.status)+' '+esc(x.origin)+' '+esc(x.reason_code)+' · '+windowName(x.tariff)+' '+money(x.actual_micro_cny)+' · '+(x.latency_ms??'—')+' ms<br><small>输入 '+x.input_tokens+' · 缓存命中 '+(x.cache_hit_tokens??'未知')+' · 输出 '+x.output_tokens+'</small></p>').join('<hr>')
   modal('模型用量',btn('stopPaid:'+(b.emergency_stop?'no':'yes'),b.emergency_stop?'解除实验停发':'紧急停止实验外发','octagon-pause','outline')+'<p>已用 '+money(b.used_micro_cny)+' / '+money(b.max_cost_micro_cny)+' · 预留 '+money(b.reserved_micro_cny)+' · 剩余 '+money(Math.max(0,b.max_cost_micro_cny-b.used_micro_cny-b.reserved_micro_cny-b.frozen_unknown_micro_cny))+'</p><small>输入 '+b.used_input_tokens+'　缓存命中 '+cache_hits+'　输出 '+b.used_output_tokens+'　冻结 '+money(b.frozen_unknown_micro_cny)+'</small><div class="scroll">'+lines+'</div>'+btn('settings','设置与预算','settings-2','primary'));return
 }
 if(a==='archive'){
 return modal('历史案例 · 研究者只读',field('本机关键词','query',c.text.slice(0,36),'text','maxlength=160 required')+field('截止日期','date',structure().as_of,'date','required')+'<small>本机词法检索。案例仅用作背景，不写入实验，不发送给模型。历史互动量不能作为政策采纳率。</small>'+submit('查找案例')+'<div class="stack" id="hits"></div>',async d=>{
 const el=$('#hits');el.textContent='正在检索本机历史案例…'
 try{let x=await api('archive',d);el.innerHTML=x.items.map(t=>'<article><small>'+esc(t.date)+' · '+esc(t.source)+' · '+esc(t.id)+'</small><p>'+esc(t.text)+'</p></article>').join('')||'未检索到匹配记录'}catch(e){el.textContent=e.message}
 return false})
 }
 if(a==='library'){
 let docs=JSON.parse(localStorage.getItem('docs31')||'[]')
 let info=await api('docs',{docs,text:c.text,date:structure().as_of})
 modal('本机资料库',btn('archive','查找本地历史案例','search','outline')+'<small>按草稿与截止日检索。勾选资料后在新实验中冻结，须另行投放给居民。</small>'+info.items.map(x=>'<details><summary>'+esc(x.title)+' · '+x.as_of+'</summary>'+esc(x.snippet)+'</details>'+check(x.doc_id,'授权本次新实验使用',c.docs.some(i=>i.doc_id===x.doc_id))).join('')+submit('保存授权')+'<details><summary>添加有权使用的资料</summary><div class="stack">'+field('标题','docTitle','')+field('资料日期','date',structure().as_of,'date')+area('docText','','maxlength=12000 rows=5 placeholder=粘贴本地资料')+btn('saveDoc','添加至本机','plus','outline')+'</div></details>',d=>{c.docs=docs.filter(x=>d[x.doc_id]);toast('已选 '+c.docs.length+' 份资料')});return}
 if(a==='saveDoc'){
 let form=Object.fromEntries(new FormData($('dialog form'))),docs=JSON.parse(localStorage.getItem('docs31')||'[]')
 if(!form.docTitle||!form.docText||!form.date)return toast('请补充标题、日期和正文')
 let hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(form.docText)))).map(v=>v.toString(16).padStart(2,'0')).join('')
 if(!docs.some(x=>x.digest===hash))docs.push({doc_id:'doc'+hash.slice(0,12),title:form.docTitle,text:form.docText,digest:hash,as_of:form.date,version:'1'})
 localStorage.setItem('docs31',JSON.stringify(docs));return act('library')
 }
 if(a==='stopPaid'){await api('emergency',{stop:v==='yes'});return act('usage')}
 if(page!==2)return (await import('./director.js')).handle({...ctx,draw,pick,download})
 const key='survey32/'+[W.exp,W.b,W.r].join('/')
 if(activeKey!==key){
   const old=JSON.parse(localStorage.getItem(key)||'{}')
   activeKey=key;step=old.step||0;sv=old.sv;draft=old.draft;state=null;preview=null
   issue=old.issue||crypto.randomUUID()
   design=old.design||{n:Math.min(W.nodes.length,100),seed:42,method:'srs',target_scope:'all',response:'full',models:0}
 }
 if(!draft){draft=(await api("catalog",{target:W.policy.target_action})).template;draft.items=draft.items.slice(0,3);draft.unaware_dk=true}
 const save=()=>{if(key===activeKey)localStorage.setItem(key,JSON.stringify({step,sv,draft,issue,design}))}
 const frame=html=>{
   if(!ctx.valid()||key!==activeKey)return
   save()
   draw("社会调查",'<div class="row spread"><small>'+esc(W.policy.title)+' · '+esc(W.b)+' · 第 '+W.r+' 轮快照</small><div class="row">'+btn('saveDraft','保存','save')+btn('duplicate','复制','copy')+btn('surveys','回收记录','history')+'</div></div><div class="phases">'+['调查对象','问卷','发放与回收','分析'].map((x,i)=>btn('phase:'+i,x,'',i===step?'on':'')).join('')+'</div><div class="sheet stack study">'+html+'</div><small>已自动保存至本浏览器。'+disclaimer+'</small>')
 }
 if(step===1&&$('.study [name=title]')){draft.title=$('.study [name=title]').value;draft.anonymous=$('.study [name=anon]').checked;save()}
 if(a==='pause'){await api('pause');return}
 if(a==='saveDraft'){save();return toast('已保存到本机')}
 if(a==='phase'){
   if(+v===3&&!sv)return toast('请先发放问卷。')
   if(sv&&+v<2)return toast('问卷已锁定，请复制后编辑。')
   if(+v===2&&!sv)await api('validateSurvey',{q:draft})
   step=+v
 }
 const composition=()=>preview?'<div class="notice"><b>总体 '+preview.N+' 人 · 抽中 '+preview.n+' 人</b><p>其中 '+preview.silent+' 人没有公开表达，'+preview.unseen+' 人尚未触达。</p><small>'+Object.entries(preview.groups).map(([g,n])=>'社区 '+(+g.slice(1)+1)+'　'+n+' 人').join('　')+'</small></div><small>'+({active:'便利样本偏向活跃居民，不能据此推断总体。',stratified:'小组样本可能不足，分析时请查看权重。',census:'覆盖抽样框全体，仍有非应答风险。',srs:'等概率抽样，不放回。名单已固定。'}[design.method])+'</small>':'当前抽样框无可用样本，请调整。'
 async function sample(){
    const id=++pendingSample
    preview=null
    try{
      const x=await api('sample',{design})
      if(id===pendingSample&&key===activeKey){preview=x;save()}
    }catch(e){if(id===pendingSample)toast(e.message)}
 }
 if(a==='loadSurvey'){sv=v;preview=null;step=2;close()}
 if(a==='resample'){design.seed++;preview=null;issue=crypto.randomUUID()}
 if(a==='duplicate'){draft=structuredClone(draft);draft.version++;step=0;sv=null;preview=null;issue=crypto.randomUUID();design={...design,models:0}}
 if(!sv&&!preview)await sample()
 if(!ctx.valid()||key!==activeKey)return
 if(!sv&&!preview)step=0
 if(a==='sample'&&preview)step=1
 if(a==='send'||a==='resume'){
    if(a==='send'&&(sv||!preview))return
    const res=await api(a==='send'?'survey':'resume',{sv,design,q:draft,frozen:preview?.frozen,cmd:issue})
    sv=res.sv;step=2;save()
 }
 if(a==='weight')weighted=!weighted
 if(a==='surveys'){
 let rows=(await api('surveyList')).rows
 return modal("回收记录",rows.map(x=>btn('loadSurvey:'+x.survey_id,esc(JSON.parse(x.questionnaire_json).title)+' · v'+x.version+' · 第 '+x.round+' 轮','file-text','outline')).join('')||'尚未发放问卷')
 }
 if(a==='item'){
 let i=+v,it=draft.items[i]||{prompt:'',type:'single',options:['是','否'],required:true,binding:'none',item_id:'Q'+crypto.randomUUID().slice(0,6),skip_rules:[]}
 const editor=area('prompt',it.prompt,'required maxlength=200 rows=2 placeholder=填写题干')+'<div class="grid">'+pick('题型','type',types,it.type)+pick('测量内容','binding',bindings,it.binding)+'</div>'+field('选择题选项，用 | 分隔','options',it.options.join('|'))+check('required','必答',it.required)+'<div class="grid">'+field('当答案为','when',it.skip_rules?.[0]?.when_value||'')+pick('跳转至','goto',{'':'顺序作答',...Object.fromEntries(draft.items.slice(i+1).map(x=>[x.item_id,x.prompt])),END:'结束'},it.skip_rules?.[0]?.goto)+'</div>'+submit('保存题目')+btn('cancelEdit','取消')
 const slot=$('#edit'+i)
 slot.innerHTML='<form class="stack notice">'+editor+'</form>'
 slot.scrollIntoView({block:'nearest'})
 slot.firstChild.onsubmit=ev=>{
 ev.preventDefault()
 const d=Object.fromEntries(new FormData(ev.target))
 try{
 if(!d.prompt.trim())throw Error('请填写题干')
 if(d.binding!=='none'&&({fact_aware:'single',fact_completed:'single',attitude_support:'likert5',blocked_reason:'multi',open_feedback:'open_text'}[d.binding]!==d.type))throw Error('测量内容与题型不符，可改为自由回答。')

 let options=d.type==='likert5'?['1','2','3','4','5']:['single','multi'].includes(d.type)?d.options.split('|').map(x=>x.trim()).filter(Boolean):[]
 if(['single','multi'].includes(d.type)&&(options.length<2||options.length>10||new Set(options).size!==options.length))throw Error('请填写 2 至 10 个不同选项')
 if(d.goto&&!d.when)throw Error('请填写跳转条件')
 if(d.goto&&options.length&&!options.includes(d.when))throw Error('跳转条件必须是本题选项之一')
 draft.items[i]={...it,prompt:d.prompt,type:d.type,binding:d.binding,required:!!d.required,options,allow_missing:['dk','na','refused'],skip_rules:d.goto?[{when_value:d.when,goto:d.goto}]:[]};save();again()
 }catch(e){toast(e.message)}
 };return
 }
 if(a==='edit'){
 let i=+v,arr=draft.items
 if(y==='up'&&i>0)[arr[i],arr[i-1]]=[arr[i-1],arr[i]]
 if(y==='copy'&&arr.length<20)arr.splice(i+1,0,{...arr[i],item_id:'Q'+crypto.randomUUID().slice(0,6)})
 if(y==='del'&&arr.length>1)arr.splice(i,1)
 }
 if(a==='template'){localStorage.setItem('template31',JSON.stringify(draft));return toast('模板已保存在本机')}
 if(a==='reuse'){draft=JSON.parse(localStorage.getItem('template31'));draft.version++}
 if(a==='five'){let version=draft.version;draft=(await api('catalog',{target:W.policy.target_action})).template;draft.version=version;draft.unaware_dk=true}
 if(a==='preview'){await api('validateSurvey',{q:draft});draft.title=$('[name=title]').value;draft.anonymous=$('[name=anon]').checked;step=2}
 if(a==='identified'){
 let z=await api('identified',{sv})
 return modal('实名调查 · 仅本机查看','<div class="scroll">'+z.answers.map(x=>'<p>'+esc(x.person_id)+' · '+esc(x.item_id)+'　'+esc(x.missing_reason||x.value_json)+' · '+esc(x.source)+'</p>').join('')+'</div>')}
 if(a==='surveyJSON'){let {estimate,design,q,r}=state;return download('调查汇总.json',{estimate,design,q,r,disclaimer})}
 if(a==='surveyCSV'){
 let rows=[['题目','有效人数','均值','加权均值','标准误'],...state.q.items.map(it=>{let o=state.estimate.estimates[it.item_id]||{};return [it.prompt,o.valid_n||0,o.unweighted_mean,o.weighted_mean,o.standard_error]})]
 return download('逐题统计.csv','\ufeff'+rows.map(r=>r.map(x=>'"'+String(x??'').replace(/^[\s=+@-]/,"'$&").replaceAll('"','""')+'"').join(',')).join('\r\n'))
 }
 if(step===0){
   frame('<h2>这次想问哪些居民？</h2><form id="sample" class="grid">'+pick('抽样框','target_scope',{all:'全体居民',aware:'已知晓',completed:'已办成',not_completed:'未办成',...Object.fromEntries(W.nodes.map(p=>[p.group,'社区 '+(+p.group.slice(1)+1)]))},design.community_id||design.target_scope)+pick('抽样方式','method',{srs:'简单随机 · 不放回',stratified:'按社区比例分层',equal:'按社区等额分层',active:'活跃便利样本',census:'全体普查'},design.allocation==='equal'?'equal':design.method)+num('计划样本量','n',design.n,1,W.nodes.length)+'</form><div id="composition"></div><details open><summary>政策短问卷 · '+draft.items.length+' 题</summary>'+draft.items.map((it,i)=>'<p>'+(i+1)+'　'+esc(it.prompt)+'</p>').join('')+'</details><div class="row">'+btn('resample','重新抽样','shuffle')+btn('sample','检查问卷','arrow-right','primary push')+'</div>')
   const form=$('#sample')
   const render=()=>{if(!form?.isConnected)return
     form.elements.n.disabled=design.method==='census'
     $('#composition').innerHTML=composition()
     $('[data-a=sample]').disabled=!preview
   }
   form.onsubmit=e=>e.preventDefault()
   form.oninput=async()=>{
     const d=Object.fromEntries(new FormData(form))
     $('[data-a=sample]').disabled=true;preview=null;pendingSample++
     if(!form.checkValidity())return
     design={response:'full',models:0,seed:design.seed,n:+d.n||design.n,target_scope:d.target_scope,method:d.method==='equal'?'stratified':d.method,allocation:d.method==='equal'?'equal':'proportional'}
     if(/^c\d+$/.test(d.target_scope)){design.community_id=d.target_scope;design.target_scope='community'}
     await sample();render()
   }
   render();return
 }
 if(step===1){
   frame('<p class="notice">总体 '+preview.N+' 人，抽中 '+preview.n+' 人，含 '+preview.silent+' 名沉默者。</p>'+field('问卷名称 · v'+draft.version,'title',draft.title)+draft.items.map((it,i)=>'<div class="row spread"><div style="flex:1;min-width:180px"><small>第 '+(i+1)+' 题 · '+types[it.type]+(it.required?' · 必答':'')+'</small><p>'+esc(it.prompt)+'</p></div><div class="line">'+ic('item:'+i,'pencil','编辑题目')+ic('edit:'+i+':up','arrow-up','上移')+ic('edit:'+i+':copy','copy','复制')+ic('edit:'+i+':del','trash-2','删除')+'</div></div><div id="edit'+i+'"></div>').join('')+'<div id="edit'+draft.items.length+'"></div><div class="row">'+(draft.items.length<20?btn('item:'+draft.items.length,'添加题目','plus','outline'):'')+btn('five','五题示例')+btn('template','保存模板')+(localStorage.template31?btn('reuse','载入模板'):'')+'</div>'+check('anon','匿名调查（关闭后可在本机查看个人作答）',draft.anonymous)+'<details><summary>从居民视角预览</summary>'+pick('当前身份','perspective',{unknown:'未触达者',done:'已办成者'})+'<div id="perspective"></div></details>'+btn('preview','核对发放信息','send','primary push'))
   $('.study [name=title]').oninput=e=>{draft.title=e.target.value;save()}
   $('.study [name=anon]').onchange=e=>{draft.anonymous=e.target.checked;save()}
   const role=$('[name=perspective]')
   role.onchange=()=>{
     const knew=role.value==='done'
     const values={fact_aware:knew?'是':'否',fact_completed:knew?'已完成':'未申请',blocked_reason:'不适用',attitude_support:knew?'可选 1 至 5':'不清楚'}
     let next='',body=''
     for(const it of draft.items){
       if(next&&next!==it.item_id)continue
       const val=values[it.binding]||'自由作答'
       body+='<p>'+esc(it.prompt)+'<br><small>'+esc(val)+'</small></p>'
       next=it.skip_rules?.find(r=>r.when_value===val||r.when_value==='*')?.goto
     }
     $('#perspective').innerHTML=body+'<small>示意预览，不计入回收，不调用模型。</small>'
   }
   role.onchange();return
 }
 if(step===2&&!sv){
   const cfg=await api('config'),{budget:b}=await api('usage')
   const f=cfg.rates?await api('forecast'):null
   const left=Math.max(0,b.max_cost_micro_cny-b.used_micro_cny-b.reserved_micro_cny-b.frozen_unknown_micro_cny)
   frame('<h2>'+esc(draft.title)+'</h2>'+composition()+'<small>'+esc(({srs:'简单随机',active:'便利样本',census:'普查',stratified:'分层随机'})[design.method])+' · '+esc(({all:'全体居民',aware:'已知晓',completed:'已办成',not_completed:'未办成',community:'社区 '+design.community_id})[design.target_scope])+'</small><div class="grid">'+pick('回答方式','answers',{rules:'离线规则',all:'全体模型',some:'部分模型，其余规则'},design.models===preview.n?'all':design.models?'some':'rules')+num('模型作答人数','sub',design.models||Math.min(preview.n,10),1,preview.n)+pick('规则应答假设','response',{full:'完全参与',selective:'选择性应答',none:'均无法联系'},design.response)+'</div><div id="quote"></div><div class="row">'+btn('phase:1','返回问卷','arrow-left')+btn('send','向 '+preview.n+' 位居民发放','send','primary push')+'</div>')
   const change=()=>{
     let m=$('[name=answers]').value,part=$('[name=sub]')
     part.closest('label').hidden=m!=='some'
     design.response=$('[name=response]').value
     design.models=m==='all'?preview.n:m==='some'?+part.value:0
     const n=design.models,ok=W.population.source!=='CSS2023_RECORDS'&&cfg.paid&&cfg.memory&&cfg.origin!=='未配置'
     $('#quote').innerHTML='<b>'+preview.n+' 份 · '+draft.items.length+' 题 · '+(draft.anonymous?'匿名':'实名')+'</b><p>'+(n?esc(cfg.model||'未设置模型')+' 作答 '+n+' 份，':'')+'规则作答 '+(preview.n-n)+' 份</p><p>预计 '+(n&&f?money(n*f[f.window])+'（按决策用量粗估）':n?'待核价':'¥0')+' · 实验余额 '+money(left)+'</p><small>发布后将锁定当前样本、问卷和时点。规则无法回答的题目标为不适用。</small>'+(n&&!ok?W.population.source==='CSS2023_RECORDS'?'<p>实录人口仅可规则作答，请改选规则。</p>':btn('settings','设置模型并授权个人记忆','settings-2','link'):'')
     $('[data-a=send]').disabled=m==='some'&&!part.checkValidity()||!!n&&!ok
     save()
   }
   $('.study').oninput=change;change();return
 }
 if(step===2){
   const info=await api('returns',{sv}),j=await api('status')
   if(!ctx.valid()||activeKey!==key)return
   draft=info.q;design=info.design
   const t=info.counts,n=Object.values(t).reduce((a,b)=>a+b,0),done=n-(t.unsent||0)-(t.technical_error||0)
   frame('<h2>'+esc(draft.title)+' · 第 '+info.at+' 轮</h2><div class="bar"><i style="width:'+done*100/n+'%"></i></div><div class="counts">'+Object.entries({sent:'已发',responded:'完整',partial:'部分',refused:'拒答',unreachable:'不可达',technical_error:'技术失败',unsent:'未发'}).map(([k,title])=>'<div><small>'+title+'</small><h2>'+(k==='sent'?done:t[k]||0)+'</h2></div>').join('')+'</div>'+
   (t.technical_error?'<p>技术失败单列，未知费用需先到右上角调用明细单独核对。</p>':'')+
   (j.running?'<div id="surveywait">正在回收…</div>'+btn('pause','暂停发放','pause','outline'):((j.error&&(t.unsent||t.technical_error)?'<p>'+esc(j.error)+'</p>'+btn('settings','调整设置'):'')+'<div class="row">'+((t.unsent||t.technical_error)?btn('resume','继续发放','play','primary'):'')+btn('phase:3','查看结果','chart-column',t.unsent?'outline':'primary push')+'</div>')))
   if(j.running)setTimeout(()=>{if(ctx.valid()&&step===2&&$('#surveywait')&&activeKey===key)again().catch(e=>toast(e.message))},380)
   return
 }
 state=await api('result',{sv,truth:a==='truth'})
 if(!ctx.valid()||activeKey!==key)return
 draft=state.q;design=state.design
 const {counts:k,estimates,optional_benchmark}=state.estimate
 const diff=optional_benchmark?.decomposition
 const items=draft.items
 if(!items.some(it=>it.item_id===question))question=items[0].item_id
 if(design.method==='active')weighted=false
 const x=estimates[question]||{}
 const graph=Object.entries(x.categories||{}).map(([name,o])=>{
   const percent=weighted?o.weighted_pct:o.pct
   return '<div><div class="row spread"><span>'+esc(name)+'</span><b>'+(percent??'—')+'% · '+o.count+' 人</b></div><div class="bar"><i style="width:'+(percent||0)+'%"></i></div></div>'
 }).join('')
 frame('<h2>'+k.unit_response_n+' 份回收 · 应答率 '+pct(k.unit_response_rate)+'</h2><small>已发 '+k.sent_n+' 份，第 '+state.r+' 轮 · '+(draft.anonymous?'匿名':'实名')+'</small>'+pick('分析题目','question',Object.fromEntries(items.map(it=>[it.item_id,it.prompt])),question)+'<div class="row spread"><b>有效 '+(x.valid_n||0)+' 份 · '+(weighted?'设计加权':'未加权')+'</b>'+(design.method==='active'?'<small>便利样本仅作样本描述</small>':btn('weight',weighted?'查看未加权':'按设计权重','scale','outline'))+'</div>'+(graph||'<p>'+(x.redacted?'小组人数不足 5，隐藏分布。':'当前没有可展示的分布。')+'</p>')+
 '<details><summary>缺失、均值与抽样误差</summary><p>均值 '+((weighted?x.weighted_mean:x.unweighted_mean)??'—')+' · 标准误 '+(x.standard_error??'—')+'</p><small>'+esc(x.se_note_zh)+' '+esc(Object.entries(x.missing_counts||{}).map(([key,n])=>key+' '+n).join('　'))+'</small></details>'+'<details><summary>社区回收比较</summary>'+Object.entries(state.groups).map(([g,val])=>'<p>社区 '+(+g.slice(1)+1)+' · '+val[1]+' / '+val[0]+'</p>').join('')+(!Object.keys(state.groups).length?'<small>存在不足 5 人的分组，隐藏社区明细。</small>':'')+'</details>'+(diff?'<p class="notice">支持量表总体均值 '+diff.T_population_true+'，报告均值 '+diff.Y_reported+'。抽样差 '+diff.sampling_coverage_diff+'，非应答差 '+diff.nonresponse_diff+'，测量差 '+diff.measurement_diff+'。</p>':a==='truth'?'<small>无同构量表或有效答案，无法分解。</small>':btn('truth','揭示模拟总体','eye','primary'))+'<div class="row">'+(state.q.anonymous===false?btn('identified','查看个人回答','user'):'')+btn('duplicate','复制为新版本','copy')+btn('surveyJSON','导出 JSON','download')+btn('surveyCSV','导出 CSV','download')+'</div>')
 $('[name=question]').onchange=e=>{question=e.target.value;again()}
}
