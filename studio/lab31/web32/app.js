import {direction,label as stanceLabel} from './stance.js'
import {map} from './map.js'
import {water,progress} from './motion.js'
import {resizeParticipation} from './participation.js'
let endWater=()=>{}
const $=s=>document.querySelector(s), main=$('main'),dialog=$('dialog'),mobile=()=>innerWidth<960
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const I=name=>'<i data-lucide="'+name+'"></i>', icons=()=>lucide.createIcons()
const btn=(a,t,i='',cl='',title='')=>'<button type="button" class="'+cl+'" data-a="'+esc(a)+'" title="'+esc(title||t)+'" aria-label="'+esc(title||t)+'">'+(i?I(i):'')+t+'</button>'
const ic=(a,i,title)=>btn(a,'',i,'icon',title)
const field=(t,k,v,type="text",attr="")=>'<label>'+t+'<input name="'+k+'" type="'+type+'" value="'+esc(v)+'" '+attr+'></label>'
const sel=(k,obj,v,attr='')=>'<select name="'+k+'" aria-label="'+k+'" '+attr+'>'+Object.entries(obj).map(([id,t])=>'<option value="'+esc(id)+'" '+(String(v)===id?'selected':'')+'>'+esc(t)+'</option>').join('')+'</select>'
const num=(t,k,v,lo=0,hi=10000)=>field(t,k,v,'number','required min="'+lo+'" max="'+hi+'"')
const submit=t=>'<button class="primary">'+t+'</button>'
const area=(k,v,attr='')=>'<textarea name="'+k+'" '+attr+'>'+esc(v)+'</textarea>'
const disclaimer='合成社会实验，不能推断真实居民或真实政策效果。'
let to
function toast(t){clearTimeout(to);let x=$("output");(dialog.open?dialog:document.body).append(x);x.textContent=t;to=setTimeout(()=>x.textContent="",4500)}
function close(){const secret=dialog.querySelector("input[type=password]");if(secret)secret.value="";document.body.append($("output"));dialog.close()}
function modal(t,body,fn){toast("");document.body.append($("output"));dialog.innerHTML='<div class="row spread"><h2>'+esc(t)+'</h2>'+ic("close","x","关闭")+'</div><form>'+body+'</form>';icons();if(!dialog.open)dialog.showModal();dialog.scrollTop=0;dialog.querySelector("form").onsubmit=async ev=>{ev.preventDefault();let b=ev.submitter;if(b)b.disabled=true;try{if(!fn||await fn(Object.fromEntries(new FormData(ev.target)))!==false)close()}catch(e){toast(e.message)}finally{if(b)b.disabled=false}}}
dialog.onclick=e=>{if(e.target===dialog && (e.clientX<dialog.offsetLeft||e.clientX>dialog.offsetLeft+dialog.offsetWidth))close()}
let createRequest,routeID=0,home,W,page=0,graph,tab='talk',active='',playing=false,speed=1,busy=false,only='',fg='',fp='',feedSeq=0,viewSeq=0,personSeq=0
let config={population:"baseline",n:60,rounds:8,mode:'abm',limit:10,seed:42,network:'sbm',network_regime:'community',event_profile:'',community_profile:'homogeneous',mix_preset:'abm',auto_reach:true,text:'',reach:20,cap:'',target:'',plans:[],docs:[]}
const names=['新建实验','社会推演','问卷与访谈','导演系统','实验复盘']
const examples=[['公交月票','bus','某市拟推行公交月票制度，每月支付100元，即可不限次数乘坐市内公交。','购买月票'],['图书馆延时','book-open','某高校计划将图书馆开放时间延长至凌晨两点，学生可以提前预约夜间座位。','预约夜间座位'],['周末门诊','hospital','周六门诊延时至20点，居民可线上预约，也可在服务台登记。试行四周。','完成预约']]
async function api(op,data={}){
 let res=await fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Lab':'31'},body:JSON.stringify({...(W?{exp:W.exp,b:W.b,r:W.r,rev:W.rev}:{}),cmd:crypto.randomUUID(),...data})})
 let x=await res.json();if(!res.ok)throw Error(x.message_zh||'请求失败，请刷新');return x
}
function nav(){ $('header').innerHTML='<div class="line">'+ic("menu","menu","工作空间").replace('icon"','icon mobile"')+'<button class="brand" data-a="page:0"><img src="/fish.svg" alt="">FisherLab</button></div><nav>'+[0,1,2,4,3].map(i=>btn('page:'+i,names[i],'',page===i?'on':'')).join('')+'</nav><div class="tools">'+(W?ic('receipts','receipt-text','调用明细与续跑'):'')+ic('history','history','历史实验')+ic('library','library','资料库')+ic('settings','settings-2','模型设置')+'</div>';icons() }
function compose(){
 const presets=home?.teaching_presets||[]
 const presetRow=home?.modern&&presets.length?'<div class="row presets34"><small>教学情境</small>'+presets.map(p=>btn('preset:'+p.id,'<strong>'+esc(p.label_zh)+'</strong><small>'+esc(p.subtitle_zh)+'</small>','','preset-chip',p.note_zh)).join('')+'</div>':''
 main.innerHTML='<section class="home enter"><canvas class="tide"></canvas><div class="compose"><div class="jump" aria-hidden="true"></div><div class="identityCycle"><h1 class="identityName">Fisher<span>Lab</span></h1><blockquote><div class="quoteLead">每一个实验的存在，都只是为了给事实一个推翻零假设的机会。</div><p lang="en">Every experiment may be said to exist only in order to give the facts a chance of disproving the null hypothesis.</p><cite>——费希尔：《实验设计》Fisher, R. A. The Design of Experiments.</cite></blockquote></div><div class="paper">'+area('prompt',config.text,'maxlength="2000" aria-label="输入政策或社会事件" placeholder="输入一项政策、社会事件，或你想研究的问题…"')+'<div class="composebar"></div></div>'+presetRow+'<div class="row examples"><small>试试示例</small>'+examples.map(([t,i],n)=>btn('example:'+n,t,i)).join('')+(!home.configured?btn('settings','连接模型','plug','link'):'')+'</div></div><div class="foot">FisherLab '+(home?.modern?'3.4':'3.3.2')+'<span>·</span>计算社会科学与政策仿真实验室</div></section>'
 $('[name=prompt]').oninput=e=>{config.text=e.target.value;config.target='';config.title='';config.event_profile='';config.auto_reach=true}
 bar();endWater=water($('.tide'),$('.jump'))
}
function announce(c){return Math.min(c.rounds,c.at||Math.max(c.rounds>=4?3:1,1+Math.round(c.rounds/3)))}
function bar(){let c=config;
if(home?.modern){
 c.at=announce(c);c.design="observe";c.condition=c.plans.length?"theory":"natural";c.outcome||="happiness"
 const regLabel=home?.network_regimes?.[c.network_regime||'community']?.label_zh?.split('（')[0]||'线下社群型'
 const epLabel=c.event_profile?home?.event_profiles?.[typeof c.event_profile==='string'?c.event_profile:c.event_profile.id]?.name_zh:'自动识别事件画像'
 let box=$(".pre34")
 if(!box){box=document.createElement("div");box.className="pre34";$(".composebar").after(box)}
 box.innerHTML=btn("outcome",(c.plans.length?"理论干预":"自然涌现")+" · "+epLabel+" · "+regLabel+" · 自然期 "+(c.at-1)+" 轮 → R"+c.at+" 官方通告"+(c.at<3?" · 事前不足":"")+" · 自动分析全部内禀指标","calendar-days","link")
}
const modeLabel=c.mode==='abm'?'离线规则':c.limit===c.n?'全员 AI':c.mix_preset==='leaders'?'核心领袖':c.mix_preset==='balanced'?'均衡混合':'混合模式'
$('.composebar').innerHTML=btn('size',c.n+' 人'+I("chevron-down"),'users')+btn('rounds',c.rounds+' 轮'+I('chevron-down'),'repeat-2')+btn('mode',modeLabel+I('chevron-down'),'cpu')+btn('advanced',c.population==='CSS2023_RECORDS'?'实录 · 本机':c.population==='css'?'校准合成':c.population==='baseline'?'合成基线':'已保存社会','sliders-horizontal','','实验设置与人口来源')+btn('page:3',c.plans.length?'导演 · '+c.plans.length:'导演方案','workflow')+btn('outcome',home?.modern?'事件与设计':'研究指标','chart-line')+btn('create','开始模拟'+I("arrow-right"),'','primary');icons()}
function structure(){
 let x=config.text.trim(),match=examples.find(a=>a[2]===x)
 return {title:config.title||match?.[0]||x.split(/[，。！？\n]/)[0].slice(0,24),text:x,target_action:config.target||match?.[3]||(/月票/.test(x)?'购买月票':/预约/.test(x)?'完成预约':/补助/.test(x)?'申请补助':'参与安排'),initial_reach_bp:config.reach*100,...(config.cap!==''?{capacity_per_round:+config.cap}:{}),channels:config.channels?[config.channels]:undefined,proposition:config.prop,as_of:config.date||new Date().toISOString().slice(0,10)}
}
function breakdown(x){
 const labels={age_band:'年龄段',education:'教育程度',occupation:'职业大类','age_band education':'年龄与教育','age_band employment':'年龄与就业','urban occupation':'城乡与职业',channel_pref:'渠道偏好',role:'合成身份'}
 return '<p>'+esc(x.version)+' · '+x.n+' 人</p><small>所有居民为合成身份。'+(x.source==='CSS2023_RECORDS'?'调查背景来自本机整行加权不放回抽样（约18–69岁），不代表全国。':x.source==='css'?'人口组别按本地加权统计生成，非全国代表性样本。':'使用合成基线。')+'行为偏好、时间安排、通勤与医疗需要均为实验假设。</small>'+Object.entries(x.counts).map(([k,m])=>'<h3>'+esc(labels[k])+'</h3><div class="breakdown">'+Object.entries(m).sort().map(([label,n])=>'<div><span>'+esc(label)+'</span><b>'+n+' 人</b></div>').join('')+'</div>').join('')
}
async function advanced(){
 home=await api('home')
 const options={CSS2023_RECORDS:'CSS2023 实录 · 本机限定',css:'CSS2023 校准合成',baseline:'透明合成基线',...Object.fromEntries(home.societies.map(x=>['saved-'+x.exp,'已保存社会 · '+(localStorage.getItem('society32/'+x.exp)||x.title)+' · '+x.seed+' · '+x.exp.slice(-4)]))}

 let p=structure(),c=config
 modal('实验设置','<label>人口来源'+sel('population',options,c.population)+'</label><details id="pop"><summary>人口构成</summary><div></div></details><div class="grid">'+field('实验名称','title',p.title,'text','maxlength=80')+field('目标行为','target',p.target_action,'text','maxlength=40')+num('首轮触达比例 (%)','reach',c.reach,0,100)+field('每轮容量','cap',c.cap,'number','min=0 max=1000 placeholder="自动，人口的 10%"')+num('随机种子','seed',c.seed,0,2147483647)+'<label>社会网络'+sel('network',{sbm:'社区网络',random:'随机网络',small_world:'小世界网络'},c.network)+'</label><label>办理渠道'+sel('channels',{'':'线上与服务台',community:'社区',online:'线上',desk:'服务台'},c.channels)+'</label>'+field('资料截止日','date',p.as_of,'date','required')+'</div>'+field('立场命题（可选）','prop',c.prop||'')+btn('page:3',c.plans.length?'已选 '+c.plans.length+' 项机制':'导演系统 · 自然演化','workflow','outline')+submit('保存设置'),d=>{
   const n=lockedN||c.n
   const manualReach=Number(d.reach)!==c.reach
   Object.assign(config,d,{seed:+d.seed,reach:+d.reach,auto_reach:manualReach?false:c.auto_reach})
   resizeParticipation(c,n);bar()
 })
 let lockedN,seq=0
 const select=$('dialog [name=population]'),seed=$('dialog [name=seed]'),box=$('#pop div'),ok=$('dialog .primary')
 async function preview(){
   const id=++seq
   seed.readOnly=select.value.startsWith('saved-')
   ok.disabled=true;box.textContent='正在生成…'
   try{
     const x=await api('population',{population:select.value,n:c.n,seed:+seed.value})
     if(seq!==id)return
     lockedN=x.n;seed.value=x.seed;box.innerHTML=breakdown(x);ok.disabled=false
   }catch(e){toast(e.message);box.textContent=e.message}
 }
 select.onchange=seed.onchange=preview
 preview()
}
async function create(runNow=false){
 let policy=structure()
 if(home?.modern)bar();if(!policy.text){$('[name=prompt]').focus();return toast("请先写下你想观察的问题，或选择一个示例")}
 if(config.mode==='hybrid'&&config.population==='CSS2023_RECORDS'){return modal('实录仅限本机','<p>原始记录及派生访谈不得外发。模型实验可以使用按 CSS2023 分布生成的虚构人物。</p>'+submit('切到校准合成并核对预算'),()=>{config.population='css';bar();close();create();return false})}
 if(config.mode==='hybrid'&&!config.confirmed)return research('estimate')
 const rid=routeID
 let b=$('[data-a=create]');if(!b)return;b.disabled=true;b.textContent='正在建立社会关系…'
 let fingerprint=JSON.stringify([config,policy]);if(createRequest?.fingerprint!==fingerprint)createRequest={fingerprint,cmd:crypto.randomUUID()}
 try{
   const x=await api('create',{...config,policy,cmd:createRequest.cmd})
   createRequest=null;config.confirmed=false
   if(routeID!==rid)return
   await openWorld(x.exp,x.b)
   if(!graph||W.exp!==x.exp||W.b!==x.b)return
   if(runNow===true&&W.mode==='hybrid'&&W.head===0){
     play().catch(e=>toast(e.message))
   }else toast("已创建 · 点左下角 ▶ 开始模拟")
 }finally{if($('.composebar'))bar()}
}
function cases34(){
 let a=W.social?.cases||[]
 main.innerHTML='<section class="workspace enter"><h1>深度访谈</h1><p>第 '+W.r+' 轮 · 选择居民后打开本人快照。仅明确选择实时访谈才会进入下一轮。</p><div class="row">'+btn('find34','按姓名或编号查找','search','outline')+(!W.social?btn("archive34","查阅历史问卷","history","outline"):"")+'</div><h2>值得访谈的居民</h2><p>按已提交记录筛选，典型取圈内中位附近。其他类别按分值取首位，种子破平，无合格者留空。传播范围不能解释为说服效果。</p><div class="cases34">'+a.map(x=>btn("case34:"+x.person,"<small>"+esc(x.category)+"　"+esc(x.group)+"</small><strong>"+esc(W.nodes.find(p=>p.id===x.person)?.name)+" · "+esc(x.person)+"</strong><span>"+esc(x.reason)+"</span>","","candidate34")).join("")+'</div></section>';icons()
}
function profile34(i){
 if(!W.social)return ""
 let s=W.social,a=s.rank[i],node=person(i)||{}
 const satTxt=node.sat==null?'NA（未获知）':node.sat
 const inf=s.influence_stats?('本轮有效影响 '+s.influence_stats.assimilated+' · 忽略 '+s.influence_stats.ignored+' · 逆反 '+s.influence_stats.rejected):''
 return '<section class="power34"><strong>地位 '+a.prior+'　影响 '+a.impact+'</strong><p>内禀幸福感 '+(node.hap??'—')+' · 事件满意度 '+satTxt+' · 出度 '+(node.k_out??'—')+' / 入度 '+(node.k_in??'—')+'</p><p>本轮触达 '+a.reach+' 人 · 响应 '+a.respond+' · 跨圈 '+a.bridge+' · 反驳 '+a.dissent+'</p>'+(inf?'<small>'+esc(inf)+'</small><br>':'')+'<small>'+esc(s.cases.filter(x=>x.person===i).map(x=>x.category+" · "+x.reason).join(" / "))+'</small><details><summary>本人关系 · 熟悉 / 信任 / 互动</summary>'+s.edges.filter(x=>x[0]===i).map(x=>'<p>'+esc(x[1])+' · '+esc(x[5])+'　'+x.slice(2,5).join(' / ')+' · 议题相似 '+(x[6]??'未知')+'</p>').join("")+'</details></section>'
}
function clearPerson(){active='';personSeq++;if($('.person')){$('.person').hidden=true;$('.stream').hidden=false}}
function route(n){
 endWater();resetLive();close();routeID++;watchSeq++;playSeq++;busy=playing=false;page=n;nav();graph?.destroy();graph=null;clearPerson()
 if(!n)compose()
 else if(!W&&n!==3)main.innerHTML='<section class="workspace empty"><h2>先创建一个虚拟社会</h2>'+btn('page:0','新建实验','plus','primary')+btn('history','打开历史实验')+'</section>'
 else if(n===1){sim();watch()}
 else if(n===2&&(home.modern||W.social))cases34()
 else {main.innerHTML='<div class="workspace" role="status">正在读取实验记录…</div>';research('view').catch(e=>toast(e.message))}
 window.scrollTo(0,0)
 icons()
}
async function seekFromStudy(r,id){
 const frame=await api("frame",{r});W=frame;tab="event";route(1);if(id)await details(id)
}
async function openWorld(exp,b='main'){
 let seq=++viewSeq
 let x=await api("frame",{exp,b,r:undefined})
 let at=Number(sessionStorage.getItem("round332/"+exp+"/"+b)??x.head)
 if(at>=0&&at<x.head)x=await api("frame",{exp,b,r:at})
 if(seq!==viewSeq)return
 W=x;tab='talk';fg=fp=only='';localStorage.setItem('last31',JSON.stringify([exp,b]));route(1)
}
const statusNames=['未收到','已知晓','行动中','已行动','行动受阻']
const status=p=>!p.aware?0:({none:1,applied:2,completed:3,blocked:4})[p.service]
const stance=p=>stanceLabel(p.att)
const originLabel=o=>({rule:'规则生成',rule_fallback:'规则补齐',deepseek:'DeepSeek',qwen:'千问（百炼）',openai:'OpenAI',compatible:'兼容模型',fact:'事件记录',mock:'模拟传输'}[o]||esc(o||'未知来源'))
const person=i=>W.nodes.find(p=>p.id===i)
const avatar=p=>btn('person:'+p.id,esc(p.name[0]),'','avatar a'+(+p.id.slice(1)%4),p.name)
function sim(){
 main.innerHTML='<section class="sim enter"><div class="statebar"></div><div class="deck '+(mobile()?'closed':'')+'"><div class="left"><div class="graph"><canvas aria-label="社会传播网络，使用查找居民打开键盘名录"></canvas><div class="maptools">'+sel('view',{latest:'本轮传播',...(W.social?{trust:'关系信任',familiar:'接触熟悉度',circle:'圈层与桥梁',position:'初始地位'}:{}),all:'累计传播',ties:'社会关系',att:'态度分布',service:'行动状态'})+sel('filter',{'':'全部居民',silent:'知晓且沉默',0:'未收到',1:'已知晓',2:'行动中',3:'已行动',4:'行动受阻'},'')+btn('search','<span class="searchlabel">查找居民</span>','search','','查找居民')+btn('panel','动态','messages-square','push')+'</div><div class="legend"></div><div class="zoom">'+ic('zoom:1','plus','放大')+ic('zoom:-1','minus','缩小')+ic('reset','scan','全局视野')+'</div><div class="tip" hidden></div><div class="progress" hidden></div></div><div class="control"></div></div><aside><div class="resize"></div><div class="stream" style="display:flex;flex-direction:column;min-height:0;height:100%"><div class="tabs"></div><div class="filter" hidden></div><div class="feed"></div></div><div class="person" hidden></div></aside></div></section>'
 graph=map($('.graph'),id=>act('person',id),status,statusNames,W.exp+'/'+W.b)
 let handle=$('.resize');handle.onpointerdown=e=>handle.setPointerCapture(e.pointerId);handle.onpointermove=e=>{if(handle.hasPointerCapture(e.pointerId))$('.deck').style.setProperty('--panel',Math.max(330,Math.min(innerWidth*.52,innerWidth-e.clientX))+'px')}
 refresh()
}
function control(){
 if(!graph)return
 const past=W.r<W.head,end=W.r===W.max
 $('.control').innerHTML=btn('play','',playing||busy?'pause':end?'rotate-ccw':'play','primary',playing||busy?'暂停':past||end?'回放':'播放')+ic('step','step-forward','下一轮')+'<input aria-label="回放轮次" type="range" min="0" max="'+W.max+'" value="'+W.r+'"><small>'+W.r+' / '+W.max+'</small>'+sel('speed',{0.5:'0.5×',1:'1×',2:'2×',4:'4×'},speed)+(past?btn('latest','返回最新','fast-forward'):W.social||home.modern?btn('page:2','访谈','messages-square'):btn('iv','<span class="label">介入</span>','radio','','介入'))+ic('more','ellipsis','更多操作')
 $('[name=speed]').onchange=e=>speed=+e.target.value
 const range=$('.control input')
 range.oninput=e=>{range.value=Math.min(W.head,+range.value);$('.control small').textContent=+range.value<W.head?'回看第 '+range.value+' 轮 · 最新 '+W.head+'/'+W.max:W.head+' / '+W.max}
 showProgress()
 range.onchange=e=>{playing=false;seek(Math.min(W.head,+range.value))}
 $('[data-a=step]').disabled=playing||busy||end
 icons()
}
function showProgress(){
 if(!graph)return
 const range=$('.control input'),x=progress(W.max,W.head,W.r,live.done,live.total)
 range.style.setProperty('--done',x.done+'%')
 range.style.setProperty('--temp',x.temp+'%')
 range.setAttribute('aria-valuetext',x.label)
 $('.control small').textContent=x.label
}
function refresh(promote=false){
 let s=W.stats
 sessionStorage.setItem('round332/'+W.exp+'/'+W.b,W.r)
 $('.statebar').innerHTML='<div class="line"><h2 title="'+esc(W.policy.text)+'">'+esc(W.policy.title)+'</h2>'+btn('history',W.b==='main'?'主线':W.b,'git-branch')+'</div><div class="stats"><small>轮次<b>'+W.r+' / '+W.max+'</b></small><small>已知晓<b>'+s.aware_n+'</b></small>'+(W.scene==='opinion'?'':'<small>已行动<b>'+s.completed_n+'</b></small>')+btn('usage',W.mode==='hybrid'?'模型决策 '+s.model_n+'/'+W.nodes.length:W.mode==='formal_abm'?'Lean 规则':'离线规则','cpu')+'</div>'
 if(home.modern&&!W.social)$('.statebar .line').insertAdjacentHTML('beforeend','<small>历史只读 · 续跑请用旧入口</small>')
 if(W.social){
 let a=W.social,p=a.plan
 $('.statebar .line').insertAdjacentHTML("beforeend",'<small class="phase34">'+(W.r<p.at?'自然期 · R'+p.at+' 公告':W.r===p.at?'公告轮':'传播期')+(a.quiet?' · 暂静':'')+'</small>')
 $('.stats').insertAdjacentHTML("afterbegin",'<small class="status34">发出 / 变化 / 待传<b>'+(a.activity||0)+' / '+(a.changed||0)+' / '+(a.backlog||0)+'</b></small>')
 }
 graph.set(W);control();loadFeed(false,promote);if(active&&!$('.person [name=q]')?.value)details(active)
}
async function seek(r){
 let seq=++viewSeq
 try{let x=await api('frame',{r});if(seq!==viewSeq||!graph)return;if(x.r<x.head&&live.r)$('.progress').hidden=true;const promote=x.r===W.head+1&&x.r===x.head;W=x;if(live.r&&W.head>=live.r){live.done=live.total=0;live.items.clear()}refresh(promote);if(W.r===W.head&&live.r===W.head+1)previewPaint()}catch(e){playing=false;toast(e.message)}
}
let watchSeq=0,playSeq=0,live={},abort,paint=0
function resetLive(){
 abort?.abort();cancelAnimationFrame(paint);paint=0;live={items:new Map(),done:0,total:0,cursor:0}
}
function previewPaint(){
 paint=0
 if(!graph||W.r!==W.head||live.r!==W.head+1)return
 const el=$('.progress')
 el.hidden=false
 el.textContent='第 '+live.r+'/'+W.max+' 轮 · '+(live.total?'已返回 '+live.done+'/'+live.total:'正在计算')+(live.retry?.size?' · '+live.retry.size+' 人重试中 · '+Math.min(...live.retry.values())+' 秒':'')
 showProgress();graph.preview(live.edges||[],live.items);renderFeed()
}
function batch(x){
 if(x.reset||live.run!==x.run){live={floor:live.r===W.head+1||!live.r?live.done:0,items:new Map(),done:0,total:0,cursor:0,run:x.run}}
 for(const e of x.events){
   if(e.seq<=live.cursor||e.experiment_id!==W.exp||e.branch_id!==W.b||e.run_id!==x.run)continue
   if(e.seq!==live.cursor+1)throw Error('需要按游标续传')
   live.cursor=e.seq
   if(e.round!==W.head+1||e.revision!==W.rev)continue
   live.r=e.round;live.done=Math.max(live.floor||0,e.done);live.total=e.total
   if(e.kind==='round_started'){
      live.edges=e.data.edges;live.received=new Map()
      for(const [,to] of live.edges)live.received.set(to,1+(live.received.get(to)||0))
   }
   if(e.kind==='retry'){live.retry??=new Map();if(e.data.seconds)live.retry.set(e.person_id,e.data.seconds);else live.retry.delete(e.person_id)}
   if(e.kind==='feed_item')live.items.set(e.person_id,e)
   if(e.kind==='preview_retracted'){live.items.clear();live.edges=[];live.received?.clear();live.retry?.clear();live.done=0}
 }
 if(!paint)paint=requestAnimationFrame(previewPaint)
}
async function listen(seq){
 abort?.abort();abort=new AbortController()
 const signal=abort.signal
 const payload=()=>({exp:W.exp,b:W.b,cursor:live.cursor,run:live.run})
 for(let tries=0;seq===watchSeq&&graph&&!signal.aborted;tries++){
   try{
    if(tries>1){
      let x=await api('events',payload());if(seq!==watchSeq||signal.aborted)return
      batch(x);if(x.closed)return;await sleep(160);continue
    }
    const res=await fetch('/api/stream',{method:'POST',headers:{'Content-Type':'application/json','X-Lab':'31'},body:JSON.stringify(payload()),signal})
    if(!res.ok||!res.headers.get('content-type')?.includes('event-stream'))throw Error('stream')
    const reader=res.body.pipeThrough(new TextDecoderStream()).getReader()
    let text=''
    while(true){
     let {done,value}=await reader.read()
     if(done||signal.aborted||seq!==watchSeq)break
     text+=value
     let frames=text.split('\n\n');text=frames.pop()
     for(let f of frames)if(f.startsWith('data: ')){
       const x=JSON.parse(f.slice(6));batch(x)
       if(x.closed){reader.cancel().catch(()=>{});return}
     }
    }
   }catch(err){if(signal.aborted)return;if(tries>3)throw Error('连接中断，请刷新恢复最新进度。')}
   await sleep(90)
 }
}

const sleep=ms=>new Promise(r=>setTimeout(r,ms))
async function watch(){
 const seq=++watchSeq
 try{while(graph&&seq===watchSeq){
 let j=await api('status');if(!graph||seq!==watchSeq)return
 let el=$('.progress');el.hidden=!j.running
 if(j.running&&j.kind==='step'){
   busy=true;control();await listen(seq);continue
 }
 if(j.running){el.textContent=({step:'第 '+(W.head+1)+' / '+W.max+' 轮',survey:'调查',compare:'对照'}[j.kind]||'任务')+' · '+(j.total?'已完成 '+j.done+' · 执行中 '+j.active+' · 排队 '+Math.max(0,j.total-j.done-j.active-(j.failed||0))+' · 失败 '+(j.failed||0):'正在计算第 '+(W.head+1)+' 轮');busy=true;control();await sleep(350);continue}
 busy=false
 if(live.r&&j.head===W.head){resetLive();graph.preview([],live.items);showProgress();renderFeed()}
 if(j.error){playing=false;showPause(j.error)}
 else if(!W.r&&!j.head&&W.mode==='hybrid'&&!playing&&!j.invalid){
   el.hidden=false
   el.innerHTML=btn('play','开始第 1 轮（计费）','play','outline')
   icons()
 }
 if((j.invalid||j.preserved)&&W.r===j.head){
   playing=false
   el.hidden=false
   live.done=j.preserved;live.r=W.head+1;live.total=W.limit||j.total||W.nodes.length;showProgress()
   const count=j.repairs?.length||0
   const why=(j.repair_details||[])[0]?.reason||''
   const issue=j.unknown?j.unknown+' 笔费用待核，已停止自动发送':count?count+' 人决策未通过校验'+(why?'（'+why.slice(0,62)+'）':''):j.error||''
   el.innerHTML='<span>本轮等待处理 · '+j.preserved+' 人已保存'+(issue?' · '+esc(issue):'')+'</span>'+btn('receipts','明细与恢复','receipt-text','outline')+(j.blocked?'':btn('step',count?'修正并续跑':'继续未完成项','play','outline'))
   icons()
 }
 if(j.head!==W.head||j.rev!==W.rev){await seek(W.r===W.head?j.head:W.r);resetLive();showProgress()}
 control();return
 }}catch(e){busy=playing=false;toast(e.message);control()}
}
function showPause(message){
 const el=$('.progress')
 if(!el)return toast(message)
 el.hidden=false
 el.innerHTML='<span>'+esc(message)+'</span>'+btn('settings','查看设置','settings-2','outline')
 icons()
}
async function step(skipInvalid=false,repairs=null){
 if(home.modern&&!W.social&&W.r===W.head){playing=false;control();return toast('历史只读。续跑请通过 V3.3.2 入口。')}
 if(!graph||busy)return
 if(W.r<W.head)return seek(W.r+1)
 if(W.r===W.max)return
 watchSeq++
 toast("");busy=true;control()
 const el=$('.progress')
 el.hidden=false
 el.textContent='正在准备第 '+(W.head+1)+' 轮…'
 const seq=watchSeq
 try{
   if(W.social&&W.mode==='hybrid'&&!repairs){
     const state=await api('status')
     if(seq!==watchSeq)return
     if(state.running||state.blocked||state.repairs?.length){
       busy=playing=false;control()
       await watch()
       if(state.running||state.blocked||!state.repairs?.length||!graph||W.rev!==state.rev)return
       const count=state.repairs.length
       const left=Math.max(0,(W.limit||W.nodes.length)-state.preserved-count)
       const world=W
       const why=(state.repair_details||[]).map(x=>'<li>'+esc(x.person)+'：'+esc(x.reason)+'</li>').join('')
       return modal('修正并续跑第 '+(W.head+1)+' 轮','<p>已保存 '+state.preserved+' 人，不会重复请求。另有 '+count+' 人决策未通过校验，每人仅授权一次修正。'+(left?'本轮还有 '+left+' 人待完成。':'')+'</p>'+(why?'<ul class="notice">'+why+'</ul>':'')+'<p>继续使用原模型和实验余额，新增请求可能计费。不会用规则替代失败决策。</p>'+submit('确认计费并续跑')+btn('settings','模型设置')+btn('close','保留断点'),async()=>{
         if(world!==W)throw Error('实验已变化，请重新核对。')
         close();await step(false,state.repairs);return false
       })
     }
   }
   await api("step",{skipInvalid,repairs:repairs||[]});if(seq===watchSeq)await watch()
 }catch(e){if(seq===watchSeq){busy=playing=false;showPause(e.message);control()}}
}
async function play(){
 const session=++playSeq
 if(playing||busy){playing=false;if(busy)await api("pause");control();return}
 let replay=W.r<W.head||W.r===W.max
 if(W.r===W.max)await seek(0)
 playing=true;control()
 while(session===playSeq&&playing&&graph&&W.r<(replay?W.head:W.max)){if(replay)await sleep(1200/speed);if(!playing||session!==playSeq)break;await step();if(!replay)await sleep(1700/speed)}
 if(session===playSeq){playing=false;control()}
}
 function renderItem(a){
 if(!a.id)return '<article class="post" data-key="system-'+a.r+'"><div class="body notice">第 '+a.r+' 轮 · '+esc(a.text)+'</div></article>'
 let p=person(a.id),q=a.quote
 // Render transmitted speech separately from the sharer's own experience.
 let body='<p data-a="person:'+p.id+'">'+esc(a.text)+'</p>'
 if(tab==='talk'&&a.kind==='relay'&&a.origin==='rule'){
   const relay=a.text.match(/^(.*?)(?:转给大家看看，(.+?)说|通知里写的是)「([\s\S]+)」$/u)
   if(relay){
     const [,own,source,quoted]=relay
     body=(own?'<p data-a="person:'+p.id+'">'+esc(own)+'</p>':'')+
       '<div class="relayed"><small>'+I('forward')+esc(source?'转自 '+source:'转发通知')+'</small>'+esc(quoted)+'</div>'
   }
 }
 return '<article class="post" data-key="'+p.id+'-'+a.r+'">'+avatar(p)+'<div class="body"><div class="row">'+btn('person:'+p.id,esc(p.name),'','name')+'<small>'+esc(p.role)+'</small>'+(a.pending?'<small class="pending">处理中</small>':'')+'<small class="push">第 '+a.r+' 轮</small></div>'+body+(q?btn('person:'+q[0],esc(person(q[0])?.name)+' · 第 '+q[2]+' 轮<br>'+esc(q[1]),'','quote'):'')+(tab==='thought'||W.mode==='hybrid'?'<small>'+originLabel(a.origin)+(tab==='thought'?' · 当轮角色自述':'')+'</small>':'')+'</div></article>'

}
let feedCount=0,feedRows=[],hasOlder=false,scope='',savedPositions=new Map(),filtersByTab=new Map(),windowEnd=0
function renderFeed(force=false,pageWindow=false){
 const box=$('.feed')
 if(!box||!graph)return
 const preview=[]
 if(W.r===W.head&&live.r===W.head+1&&(!+only||+only===live.r)){
   if(tab==='event')for(const [id,n] of live.received||[]){
     if(fp&&fp!==id||fg&&person(id)?.group!==fg)continue
     preview.push({id,text:'本轮收到 '+n+' 条消息',r:live.r,kind:'receipt',origin:'fact',pending:true,key:'received/'+live.r+'/'+id})
   }
   for(const [id,e] of live.items){
     if(fp&&fp!==id||fg&&person(id)?.group!==fg)continue
     const x=e.data
     const text=tab==='thought'?x.thought:tab==='talk'?x.text:
       ({apply:'选择提交申请',retry:'选择重新申请'}[x.service]|| (x.comm==='challenge'?'提出质疑':'已返回决策'))
     if(text)preview.push({id,text,r:e.round,kind:x.comm,origin:e.source,pending:true,key:e.event_id})
   }
 }
 const items=feedRows.concat(preview)
 const frozen=active||!getSelection().isCollapsed||box.scrollHeight-box.scrollTop-box.clientHeight>42
 const prev=+box.dataset.total||0
 let fresh=$('.stream .fresh')
 const pending=!!box.querySelector('.pending')
 if(!force&&!pageWindow&&frozen&&items.length>=prev&&prev&&!(pending&&!preview.length)){
    const count=items.length-prev
    if(count&&!fresh){box.insertAdjacentHTML('beforebegin',btn('fresh','新动态 '+count+' 条','arrow-down','fresh'));icons()}
    else if(count)fresh.textContent='新动态 '+count+' 条'
    return
 }
 fresh?.remove()
 const pos=box.scrollTop
 box.dataset.total=items.length
 if(force||!pageWindow&&(!frozen||!windowEnd))windowEnd=items.length
 windowEnd=Math.min(windowEnd,items.length)
 const lo=Math.max(0,windowEnd-80)
 const old=new Map([...box.children].map(el=>[el.dataset.entry,el]))
 const rows=items.slice(lo,windowEnd)
 const desired=[]
 function add(key,html,signature){
    let node=old.get(key)
    if(!node||node.dataset.signature!==signature){
       const tmp=document.createElement('template');tmp.innerHTML=html()
       if(node){node.replaceChildren(...tmp.content.firstElementChild.childNodes)}
       else node=tmp.content.firstElementChild
       node.dataset.entry=key;node.dataset.signature=signature
    }
    desired.push(node);old.delete(key)
 }
 if(lo||hasOlder)add('older',()=>btn('older','更早的动态','chevrons-up','link'),'a')
 rows.forEach(a=>add(a.key,()=>renderItem(a),a.pending?'p':'c'))
 if(windowEnd<items.length)add('later',()=>btn('later','较新的动态','chevrons-down','link'),'b')
 if(!rows.length)add('empty',()=>'<div class="empty"><p>'+(W.r||live.r?'当前范围内暂无记录':'播放第 1 轮，观察谁先收到消息')+'</p>'+(tab==='talk'&&W.mode==='hybrid'?btn('tab:thought','查看想法','cloud','outline'):'')+'</div>','e')
 old.forEach(x=>x.remove())
 desired.forEach((node,i)=>{if(box.children[i]!==node)box.insertBefore(node,box.children[i]||null)})
 if(box.querySelector('[data-lucide]:not(svg)'))icons()
 box.scrollTop=pageWindow?0:force||!frozen?box.scrollHeight:pos
}
async function loadFeed(more=false,promote=false){
 let seq=++feedSeq,box=$('.feed')
 const next=[W.exp,W.b,tab,fg,fp,only].join('/')
 if(scope!==next||+box.dataset.at>W.r||!box.dataset.scope){
   if(scope&&box.dataset.scope)savedPositions.set(scope,box.scrollTop)
   scope=next;feedRows=[];windowEnd=feedCount=0;hasOlder=false;box.replaceChildren();box.dataset.total=0
 }
 box.dataset.scope=scope;box.dataset.at=W.r
 $('.tabs').innerHTML=Object.entries({talk:'讨论',thought:'想法',event:'事件'}).map(([k,t])=>btn('tab:'+k,t,'',k===tab?'on':'')).join('')+ic('filters','list-filter','筛选动态').replace('icon"','icon push"')+ic('panel','panel-right-close','收起动态')
 icons()
 if(more&&windowEnd>80){windowEnd-=50;box.scrollTop=0;return renderFeed(false,true)}
 const delta=promote&&!only&&W.r>0
 const x=await api('feed',{tab,group:fg,pid:fp,only:delta?W.r:+only,promote:delta,offset:more?feedCount:0})
 if(seq!==feedSeq||!box.isConnected)return
 const seen=new Map((more||delta?feedRows:[]).map(a=>[a.key,a]))
 for(const a of x.items.reverse()){
    a.key=a.key||[W.b,a.r,a.id,a.text].join('/')
    seen.set(a.key,a)
 }
 feedRows=[...seen.values()].sort((a,b)=>a.r-b.r||b.key.localeCompare(a.key))
 feedCount=feedRows.length;hasOlder=delta?hasOlder||x.more:x.more
 if(more)windowEnd=Math.min(80,feedCount)
 renderFeed(false,more)
 if(more)box.scrollTop=0
 else if(savedPositions.has(next)){box.scrollTop=savedPositions.get(next);savedPositions.delete(next)}
}
function filters(){
 let el=$('.filter');el.hidden=false
 el.innerHTML=sel("group",{'':'社区',...Object.fromEntries([...new Set(W.nodes.map(p=>p.group))].map(g=>[g,'社区 '+(+g.slice(1)+1)]))},fg)+sel('pid',{'':'人物',...Object.fromEntries(W.nodes.map(p=>[p.id,p.name]))},fp)+sel('only',{'':'轮次',...Object.fromEntries(Array.from({length:W.r},(_,i)=>[i+1,'第 '+(i+1)+' 轮']))},only)+ic('clear','x','清除筛选')
 el.onchange=()=>{fg=$('[name=group]').value;fp=$('[name=pid]').value;only=$('[name=only]').value;loadFeed()};icons()
}
async function details(id){
 let seq=++personSeq,p=person(id);if(!p)return
 if(active!==id)graph.focus(id)
 active=id;$('.deck').classList.remove('closed');$('.stream').hidden=true
 let el=$('.person');el.hidden=false;el.dataset.asOf=W.r;if(el.dataset.pid!==id){el.textContent="正在读取个人经历…";el.dataset.pid=id}
 let x=await api('person',{pid:id});if(seq!==personSeq||!graph)return
 let a=x.choices.at(-1),v=x.profile
 const labels={age_band:'2023 约龄',gender:'性别',occupation:'职业',employment:'工作情况',income_band:'2022 年收入组',urban:'城乡',hukou:'户口',marital:'婚姻',education:'教育',cost_sensitivity:'成本敏感度',need:'场景需要',time_access:'时间可及',verify_tendency:'核实倾向',digital_access:'数字便利',a1c1:'出生年',b11a1:'2022 年个人总收入（元）',PincomR:'校正年收入（元）',PincomR5:'年收入五档',d3b7_1:'幸福感 A',d3b_7:'幸福感 B',d3a6:'生活满意度',g3a_15:'地方政府工作',g3a_1:'医疗服务',g3a_2:'社会保障',e5_6:'社保满意度',f1a_3:'区县政府信任',weight:'输入权重'}
 const fields=(o,values)=>'<dl class="factlist">'+Object.entries(o).map(([k,t])=>'<dt>'+esc(labels[k]||k)+'</dt><dd>'+esc(t)+(values?' · '+k+' ['+esc(values[k]??'—')+']':'')+'</dd>').join('')+'</dl>'
 const card='<details open><summary>'+(v.css?'CSS2023 调查背景 · 本机':'合成背景')+'</summary>'+fields(v.background)+(v.css?'<details><summary>本机测量与变量 · '+esc(v.css.version)+'</summary><small>调查年约 '+v.css.age+' 岁 · 多题证据推定卷别 '+v.css.form+'。政策判断和身份均为虚构。</small>'+fields(v.css.labels,v.css.values)+'</details>':'')+'</details><details><summary>场景假设 · 规则分值 / 10000</summary>'+fields(v.scenario)+'</details>'

 el.innerHTML='<div class="row spread">'+btn('back','返回动态','arrow-left')+ic('back','x','关闭人物')+'</div><div class="line">'+avatar(p)+'<div><h2>'+esc(p.name)+'</h2><small>'+id+' · 社区 '+(+p.group.slice(1)+1)+' · '+esc(p.role)+'</small></div></div><div class="notice">'+statusNames[status(p)]+'　'+(p.aware?stance(p):'尚无政策意见')+'　'+(p.spoken?'已表达':'未表达')+'</div><p>'+esc(v.role_summary)+'</p>'+profile34(id)+card+(a?.chosen.private_reflection?'<small>第 '+W.r+' 轮自述 · '+originLabel(a.source)+'</small><p>'+esc(a.chosen.private_reflection)+'</p>':'')+'<div class="row">'+btn('mine','只看此人动态','list-filter','link')+(W.social||home.modern?'':btn('iv:'+id,'定向介入','radio','link'))+'</div><details><summary>社会关系 · '+W.ties[id].length+' 人</summary><div class="row">'+W.ties[id].map(i=>btn('person:'+i,esc(person(i).name))).join('')+'</div></details><details><summary>个人经历与决策依据 · '+x.events.length+' 条收件</summary>'+x.notes.map(n=>'<p class="notice">第 '+n[0]+' 轮记忆摘要 · '+esc(n[1])+'</p>').join('')+x.events.map(e=>'<p>第 '+e.round+' 轮 · '+esc(e.source_label)+'<br>'+esc(e.text)+'</p><small>'+esc(e.receipt_id)+'</small>'+(e.channel==='social'?btn('trace:'+e.receipt_id,'追溯传播路径','route','link'):'')).join('<hr>')+x.choices.map(a=>'<p>第 '+a.round+' 轮 '+esc(a.daily?.text||a.chosen.text||'沉默')+'</p><small>'+esc(a.chosen.reason_code)+' '+esc(a.relevant_receipt_ids.join(' '))+'</small>'+(!a.contributions?.length?'':'<p>'+a.contributions.map(d=>esc(d.id)+' · '+d.channel+' '+(d.delta>=0?'+':'')+d.delta).join('，')+'</p><small>申请概率分点 '+a.gates?.base.apply+' → '+a.gates?.final.apply+'，抽数 '+a.gates?.draws.apply+'</small>')).join('')+'</details><h3>深度访谈</h3><small>第 '+W.r+' 轮快照 · 事后访谈不改变社会状态</small>'+x.thread.map(t=>{const rg=t.facts?.rag;const rf=t.facts?.reflection;const ragBadge=rg?'<details class="rag34"><summary>本地 RAG 记忆与反思 · '+esc(rg.mode==='local_onnx_hybrid'?'BGE-zh-v1.5 语义向量':'词法降级')+(rg.dim?' ('+rg.dim+'维)':'')+(rf?' · '+(rf.source==='model_reflect'?'模型独立反思':'规则反思'):'')+'</summary><small>意图：'+esc(rg.intent||'general')+(rf?' · 心情：'+esc(rf.mood||'')+' · 顾虑：'+esc(rf.key_concern||''):'')+'</small>'+(rf?.recalled_impressions?.length?'<p>'+rf.recalled_impressions.map(s=>esc(s)).join('；')+'</p>':'')+(rg.hits?.length?'<small>召回 '+rg.hits.length+' 条：'+rg.hits.slice(0,4).map(h=>esc(h.layer)+'@R'+h.round+(h.vector_sim!=null?'(cos='+h.vector_sim+')':'')).join(' · ')+'</small>':'')+'</details>':'';return '<p class="notice">'+esc(t.question)+'</p><p>'+esc(t.answer)+'</p><small>'+(t.facts.live?'实时干预 → R'+t.facts.effective+' · ':'历史观察 · ')+originLabel(t.source)+' · '+esc(t.facts.stance)+' · '+esc(t.facts.rationale||'')+' · '+esc(t.evidence_ids.join(' '))+'</small>'+ragBadge}).join('')+'<div class="row">'+(W.social&&!p.aware?['今天在忙什么？','最近和谁交流过？','什么变化会影响你？']:['最早怎么知道的？','为什么还没办？','什么变化会影响你？']).map(t=>btn('askfill:'+t,t,'','outline')).join('')+'</div>'+area('q','','rows=2 maxlength=240 placeholder="向'+esc(p.name)+'提问…"') +(W.social&&W.r===W.head&&W.r<W.max?'<label class="power34 line"><input type="checkbox" name="live34">实时访谈会影响后续模拟，计入下一轮私人记忆</label>':'')+'<label class="line"><input type="checkbox" name="online" '+(v.css?'disabled':'')+'>'+(v.css?'实录仅离线访谈':esc(x.interview_label))+'</label>'+btn('ask','发送问题' ,'send','primary')
 if(!x.thread.length)el.scrollTop=0;else el.scrollTop=el.scrollHeight
 icons()
}
function back(){clearPerson();graph.focus('');if(mobile())$('.deck').classList.add('closed');else $('[data-a=search]').focus()}
function search(){
 modal('查找居民',field('姓名、编号或角色','term','',"search",'autofocus')+'<div class="scroll"></div>')
 let t=$('[name=term]'),box=$('dialog .scroll'),n=0
 const update=()=>{let list=W.nodes.filter(p=>(p.name+p.id+p.role).toLowerCase().includes(t.value.toLowerCase()))
 box.innerHTML=list.slice(n,n+40).map(p=>btn('person:'+p.id,p.name+'　'+p.id+'　'+p.role+' · '+statusNames[status(p)],'','row')).join('')+'<div class="row spread">'+(n?'<button type="button" id="prev">上一页</button>':'')+(n+40<list.length?'<button type="button" id="next">下一页</button>':'')+'</div>';box.scrollTop=0;for(let k of ['prev','next'])if($('#'+k))$('#'+k).onclick=()=>{n+=k==='prev'?-40:40;update()}}
 t.oninput=()=>{n=0;update()};update()
}
function intervene(pid){
 playing=false;control()
 if(W.r!==W.head||W.r===W.max)return toast("请从未结束的历史轮次建立分支")
 modal('介入推演',W.scheduled.map(x=>'<small>第 '+x.r+' 轮已有 '+x.items.length+' 项介入</small>').join('')+'<label>发布对象' +sel("who",{'':'全体居民',...Object.fromEntries(W.nodes.map(p=>[p.group,'社区 '+(+p.group.slice(1)+1)])),...Object.fromEntries(W.nodes.map(p=>[p.id,p.name]))},pid)+'</label>'+area("message","","rows=3 maxlength=320 placeholder=补充说明或回应居民疑问")+btn("fillPolicy","填入本分支政策","file-text","link")+(W.sources.length?'<label>投放冻结资料'+sel("doc",{"":"不投放",...Object.fromEntries(W.sources.map(d=>[d.doc_id,d.title]))})+'</label>':'')+'<label class="line"><input type="checkbox" name="help">本轮增设服务台协助</label><label class="line"><input type="checkbox" name="fix">协助选中居民补齐材料</label>'+num("投放比例（所选对象中随机抽取 %）","ratio",100,1,100)+num("生效轮次","when",W.r+1,W.r+1,W.max)+field("仅该轮调整办理容量（可选）","cap","","number","min=0 max=1000")+submit("记录介入"),async d=>{
 let items=[],ids=W.nodes.filter(p=>!d.who||p.id===d.who||p.group===d.who).map(p=>p.id)
 let rand=+d.when*31+W.rev+19
 for(let i=ids.length-1;i>0;i--){rand=(rand*16807)%2147483647;let j=rand%(i+1);[ids[i],ids[j]]=[ids[j],ids[i]]}
 ids=ids.slice(0,Math.ceil(ids.length*(+d.ratio)/100))
 if(d.message.trim())items.push({kind:'inst_targeted',text:d.message,target_ids:ids})
 if(d.doc)items.push({kind:'inst_targeted',text:'资料索引 '+d.doc,target_ids:ids})
 if(d.help)items.push({kind:'assistance',value:true})
 if(d.fix)items.push({kind:'fix_docs',target_ids:ids})
 if(d.cap!=='')items.push({kind:'capacity',value:+d.cap})
 await api('intervene',{items,when:+d.when});await seek(W.r);toast('已记录，将于第 '+d.when+' 轮生效')
 })
}
async function act(a,v,y){
 let c=config
 switch(a){
 case 'case34':route(1);return details(v)
 case 'find34':route(1);return search()
 case 'archive34':{let x=await api('surveyList');return modal("历史问卷 · 只读",btn("page:4","复盘及导出历史表","download","outline")+x.rows.map(a=>'<details><summary>'+esc(JSON.parse(a.questionnaire_json).title)+'　R'+a.round+'</summary><p>'+esc(a.status)+'</p>'+JSON.parse(a.questionnaire_json).items.map(it=>'<p>'+esc(it.prompt)+'</p>').join("")+'</details>').join("")||"本实验无问卷记录")}
 case 'menu':return $('nav').classList.toggle('open')
 case 'page':return route(+v)
 case 'close':return close()
 case 'preset':{
   const p=(home?.teaching_presets||[]).find(x=>x.id===v)
   if(!p)return
   Object.assign(c,{text:p.text,title:p.title,target:p.target_action,rounds:p.rounds,at:p.at,event_profile:p.event_archetype,network_regime:p.network_regime,community_profile:p.community_profile,scene:p.scene,reach:p.reach,cap:p.cap,auto_reach:false,confirmed:false})
   $('[name=prompt]').value=p.text;bar();toast('已加载情境：'+p.label_zh+'（'+p.note_zh+'）')
   return $('[name=prompt]').focus()
 }
 case 'example':c.text=$('[name=prompt]').value=examples[v][2];c.title=c.target=c.event_profile='';c.auto_reach=true;return $('[name=prompt]').focus()
 case 'size':case 'rounds':{if(a==='size'&&c.population.startsWith('saved-'))return toast('已保存社会的人数固定。请先在实验设置中更换人口来源。');let n=a==='size',k=n?'n':'rounds',t=n?'虚拟居民人数':'推演轮数';return modal(t,num(t,k,c[k],n?2:1,n?1000:30)+submit('确定'),d=>{if(n)resizeParticipation(c,+d[k]);else{c[k]=+d[k];if(home?.modern)c.at=undefined;c.confirmed=false}bar()})}
 case 'advanced':return advanced()
 case 'outcome':{
   if(home?.modern){
     const eOpts={'':'自动识别（推荐）',...Object.fromEntries(Object.entries(home.event_profiles||{}).map(([k,o])=>[k,o.name_zh]))}
     const curEp=typeof c.event_profile==='string'?c.event_profile:(c.event_profile?.id||'')
     return modal('事件画像与研究设计',field('研究问题','question',c.question||structure().title,'text','maxlength=140')+'<div class="grid"><label>事件类型画像'+sel('event_profile',eOpts,curEp)+'</label><label>场景'+sel('scene',{mixed:'混合（传播 + 行动）',opinion:'纯舆论争议',service:'公共服务'},c.scene||'mixed')+'</label><label>圈层先验'+sel('community_profile',{homogeneous:'同质基准',heterogeneous:'异质圈层（教学推荐）'},c.community_profile||'homogeneous')+'</label>'+num('公告轮 · 启动后锁定','at',c.at||3,1,c.rounds)+'</div><p class="notice"><strong>无需手动指定单一因变量：</strong>模拟将自动把一般幸福感、信任、态度、动态影响、表达与行动作为节点内禀属性逐轮记录，并在结束后用 Stata 18 MP <strong>全量分析全部可检指标</strong>（附 BH-FDR q 值与完整 500 次置换）。事件满意度在获知前严格保持 NA，绝不填零。</p><small>第 0 轮为基线；公告轮之前严格零泄露。异质圈层仅调整合成行为先验，不改写本机 CSS2023 原始记录。</small>'+submit('保存研究设计'),d=>{Object.assign(config,{question:d.question,event_profile:d.event_profile,scene:d.scene,community_profile:d.community_profile,at:+d.at,outcome:'happiness',auto_reach:!d.event_profile?true:false});bar()})
   }
   return modal('研究指标与对照',field('研究问题','question',c.question||structure().title,'text','maxlength=140')+'<div class="grid"><label>场景'+sel('scene',{mixed:'混合',opinion:'纯舆论',service:'公共服务'},c.scene)+'</label><label>主因变量'+sel('outcome',{reach:'信息触达',satisfaction:'事件满意度（规则代理）',happiness:'模拟幸福感',public:'当轮公开支持',private:'知晓者私人立场',participation:'行动参与',trust:'信任',voice:'表达选择',custom:'自定义综合分'},c.outcome)+'</label>'+num('综合分中私态权重 % · 余量为信任','customWeight',c.customWeight??50,0,100)+field('指标名称（可选）','customY',c.customY||'','text','maxlength=40')+'<label>预期方向'+sel('direction',{higher:'升高',lower:'降低',uncertain:'不确定'},c.direction)+'</label><label>设计'+sel('design',{observe:'单组观察',random:'随机分半 · 处理组定向触达'},c.design)+'</label>'+num('处理开始轮','at',c.at||1,1,c.rounds)+'</div><p>第 0 轮为基线。</p><small>满意度为知晓后内禀代理。</small>'+submit('保存研究设计'),d=>{if(d.scene==='opinion'&&d.outcome==='participation')throw Error('纯舆论场景没有行动结果');Object.assign(config,d,{at:+d.at});bar()})
 }
 case 'create':return create()
 case 'createOnly':if(dialog.open&&dialog.querySelector('[data-run-model]')){close();c.confirmed=true;try{await create(false)}finally{c.confirmed=false}}return
 case 'history':playing=false;control();home=await api("home");return modal("历史实验",home.worlds.map(w=>btn('open:'+w.exp+':'+w.b,esc(w.title)+' · '+esc(w.b)+' · 第 '+w.head+' 轮','history','outline')).join('')||'<p class="empty">还没有本机实验</p>')
 case 'open':return openWorld(v,y)
 case 'play':return play()
 case 'step':return step()
 case 'receipts':{
    const {tasks,ledger}=await api('receipts')
    modal('调用明细与断点','<p>只续跑已授权且安全的任务。核实平台账单后再处理未知费用。重新授权只开放一次新尝试，保留旧占款。</p>'+tasks.map((x,i)=>'<div class="notice">'+esc(x.task_kind+' · '+(x.person_id||'')+' · '+x.model+' · 第 '+x.round+' 轮 · '+x.attempts+' 次 · '+x.status)+'<p>'+esc(x.detail_zh)+'</p>'+(x.status==='SENDING'?'':btn('permit:'+i,'授权新尝试 · 最多 ¥'+(x.reserved_micro_cny/1e6).toFixed(6)))+'</div>').join('')+'<small>共 '+ledger.filter(x=>x.event==='send').length+' 次请求 · 模拟点击继续，其他任务回原入口续跑</small>'+btn('faultFile','导出回执 JSON','download')+btn('settings','设置与预算')+btn('close','保留断点并关闭'))
    dialog.querySelectorAll('[data-a^="permit:"]').forEach(el=>el.onclick=async ev=>{
      ev.stopPropagation()
      const x=tasks[+el.dataset.a.split(':')[1]],duplicate=x.status==='UNKNOWN'
      if(!confirm((duplicate?'原请求可能已经收费，新尝试可能重复计费。':'')+'确认单独授权本任务再尝试一次？本次最多 ¥'+(x.reserved_micro_cny/1e6).toFixed(6)))return
      try{await api('authorize',{task:x.task_id,attempt:x.attempts,duplicate});el.disabled=true;toast('已授权，回原入口继续')}catch(e){toast(e.message)}
    })
    $('[data-a=faultFile]').onclick=ev=>{ev.stopPropagation();const link=document.createElement('a');link.href=URL.createObjectURL(new Blob([JSON.stringify(ledger,null,2)],{type:'application/json'}));link.download='attempts.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000)}
    return
 }
 case 'moment':{await seekFromStudy(+v,y);return}
 case 'latest':playing=false;return seek(W.head)
 case 'zoom':return graph.zoom(+v)
 case 'reset':if(active)back();return graph.reset()
 case 'panel':if(active)return back();return $('.deck').classList.toggle('closed')
 case 'tab':{
    filtersByTab.set([W.exp,W.b,tab].join('/'),[fg,fp,only])
    tab=v
    ;[fg,fp,only]=filtersByTab.get([W.exp,W.b,tab].join('/'))||['','','']
    if(+only>W.r)only=''
    if(!$('.filter').hidden||fg||fp||only)filters()
    return loadFeed()
 }
 case 'fresh':return renderFeed(true)
 case 'older':return loadFeed(true)
 case 'later':windowEnd+=50;return renderFeed(false,true)
 case 'filters':return filters()
 case 'clear':fg=fp=only='';$('.filter').hidden=true;return loadFeed()
 case 'search':return search()
 case 'person':close();playing=false;control();return details(v)
 case 'back':return back()
 case 'mine':fp=active;fg=only='';back();$('.deck').classList.remove('closed');filters();return loadFeed()
 case 'askfill':$('[name=q]').value=v;return $('[name=q]').focus()
 case 'ask':{let id=active;let z=await api('ask',{pid:id,live:!!$('[name=live34]')?.checked,r:+$('.person').dataset.asOf,online:$('[name=online]').checked,question:$('[name=q]').value});if(z.warning_zh)toast(z.warning_zh);if(active===id)return details(id);break}
 case 'fillPolicy':$('[name=message]').value=W.policy.text.slice(0,320);return
 case 'iv':close();return intervene(v)
 case 'trace':{let data=await api('trace',{receipt:v});return modal('传播路径',data.path.map(x=>'<article class="stack"><small>第 '+x.round+' 轮 · '+esc(x.source_label)+' → '+esc(person(x.recipient_id).name)+'</small><p>'+esc(x.text)+'</p>'+btn('person:'+x.recipient_id,'定位收件人','locate','link')+'</article>').join('<hr>'))}
 case 'more':playing=false;control();return modal("第 "+W.r+" 轮",'<p>'+esc(W.policy.text)+'</p>'+(W.social||home.modern?'':btn('branch','从此轮建立分支','git-branch','primary'))+btn('page:4','查看复盘与导出','chart-line')+btn('usage','查看模型用量','cpu'))
 case 'branch':{let p=W.policy
 return modal('从第 '+W.r+' 轮建立分支','<small>保留本轮及之前的经历。调整后的文本仅在后续投放时可见，已送达的消息不变。</small>'+area('text',p.text,'required rows=4')+num('每轮办理容量','capacity_per_round',p.capacity_per_round,0,1000)+num('成本强度（按敏感度扣减需求分点）','cost_bp',p.cost_bp||0)+'<label>渠道'+sel('channels',{'':'线上与服务台',community:'社区',online:'线上',desk:'服务台'},p.channels.length===1?p.channels[0]:'')+'</label><label class="line"><input type="checkbox" name="change">替换为导演方案（'+c.plans.length+' 项）</label>'+field('变更说明','note','')+submit('建立分支'),async d=>{let x=await api("branch",{note:d.note,patch:{text:d.text,channels:d.channels?[d.channels]:['online','desk'],cost_bp:+d.cost_bp,capacity_per_round:+d.capacity_per_round},plans:d.change?c.plans:undefined});await openWorld(x.experiment_id,x.branch_id)})}
 default:return research(a,v,y)
 }}
document.addEventListener("click",async e=>{let b=e.target.closest('[data-a]');if(!b||b.disabled)return;let args=b.dataset.a.split(':');b.disabled=true;try{await act(...args)}catch(err){toast(err.message)}finally{b.disabled=false}})
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!dialog.open){if(active)back();else if(mobile())$('.deck')?.classList.add('closed');$('nav').classList.remove('open')}})
async function research(a,v,y){
 const rid=routeID,valid=()=>routeID===rid
 const {handle}=await import('./research.js');if(!valid())return
 return handle({breakdown,valid,watch,a,v,y,$,main,home,W,page,config,api,btn,ic,esc,sel,field,num,area,submit,modal,toast,close,route,icons,create,bar,structure,disclaimer,act})
}
matchMedia('(max-width:959px)').addEventListener('change',e=>{if(graph&&!active)$('.deck').classList.toggle('closed',e.matches)})
try{home=await api("home");
if(home.modern){names[2]="深度访谈";document.title="FisherLab 3.4 · 社会实验室"}
let last=JSON.parse(localStorage.getItem('last31')||'null');if(last&&home.worlds.some(w=>w.exp===last[0]&&w.b===last[1]))await openWorld(...last);else route(0)
}catch(e){route(0);toast(e.message)}
