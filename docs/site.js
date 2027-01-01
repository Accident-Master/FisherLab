'use strict'
const q=s=>document.querySelector(s)
const track=q('#time'),play=q('#play'),plot=q('#spread')
const svg=(tag,attrs)=>{
  const el=document.createElementNS(plot.namespaceURI,tag)
  for(const [name,v] of Object.entries(attrs))el.setAttribute(name,v)
  return el
}
const {first,n,rounds,at,speakers,completed,activity}=sample
// Build immutable round snapshots so dragging backwards never leaks future activity.
const service=Array(n).fill('none'), spoken=new Set(), applicants=new Set()
const frames=activity.map(events=>{
  const changed=new Set()
  for(const state of ['applied','completed','blocked']){
    for(const id of events[state]){
      service[id]=state
      changed.add(id)
    }
  }
  const active=new Set(events.speaking)
  const firstTalk=new Set(events.speaking.filter(id=>!spoken.has(id)))
  for(const id of active)spoken.add(id)
  const retries=events.applied.filter(id=>applicants.has(id)).length
  events.applied.forEach(id=>applicants.add(id))
  return {service:service.slice(),changed,active,firstTalk,spoken:new Set(spoken),applicants:applicants.size,retries}
})
const unknown=['未获知','#c5d7d3'], waiting=['已知未办','#6c9fca']
const serviceKeys={none:waiting,applied:['办理中','#e4a02d'],completed:['已办妥','#04776a'],blocked:['受阻','#d46552']}
const keys={
  service:[unknown,...Object.values(serviceKeys)],
  discussion:[unknown,['未发言','#a1b7ce'],['曾发言','#5783ab'],['首次发言','#de9138'],['再发言','#087969']],
  reach:[unknown,['直接获知','#de9138'],['经居民获知','#087969']]
}
let view='service'
const viewButtons=document.querySelectorAll('[data-view]')
for(const button of viewButtons)button.onclick=()=>{
  view=button.dataset.view
  for(const b of viewButtons)b.setAttribute('aria-pressed',String(b===button))
  show(+track.value)
}
function classify(i,entry,f){
  if(!entry)return 0
  if(view==='service')return keys.service.indexOf(serviceKeys[f.service[i]])
  if(view==='reach')return entry[2]===-1?1:2
  if(f.active.has(i))return f.firstTalk.has(i)?3:4
  return f.spoken.has(i)?2:1
}
// Pack each first-receipt tree together on a serpentine grid.
const children=Array.from({length:n},()=>[]), order=[]
for(const [i,,parent] of first)if(parent>=0)children[parent].push(i)
function visit(i){order.push(i);children[i].forEach(visit)}
first.filter(t=>t[2]===-1).forEach(([i])=>visit(i))
const byId=new Map(first.map(t=>[t[0],t]))
for(let i=0;i<n;i++)if(!byId.has(i))order.push(i)
const positions=[]
order.forEach((id,k)=>{
  const row=Math.floor(k/40), col=row%2?39-k%40:k%40
  positions[id]=[15+col*15.2+5*Math.sin(row*.62),18+row*13+6*Math.sin(col*.28)]
})
const edgeLayer=plot.appendChild(svg('g',{}))
const dots=positions.map(([cx,cy])=>plot.appendChild(svg('circle',{cx,cy,r:4})))
const route=q('#route'), routeHelp=route.textContent
const trace=plot.appendChild(svg('polyline',{fill:'none',stroke:'#b65e1c','stroke-width':2.5,'pointer-events':'none'}))
function clearRoute(){
  trace.removeAttribute('points')
  route.textContent=routeHelp
}
dots.forEach((dot,i)=>{
  function inspect(){
    const r=+track.value
    let node=i, hops=[]
    while(byId.has(node)&&byId.get(node)[1]<=r){
      hops.push(node)
      node=byId.get(node)[2]
    }
    trace.setAttribute('points',hops.map(id=>positions[id].join(',')).join(' '))
    route.textContent=dot.firstChild.textContent
  }
  dot.onpointerenter=dot.onclick=inspect
})
plot.onpointerleave=e=>{if(e.pointerType==='mouse')clearRoute()}
let timer
function pause(){
  clearInterval(timer)
  timer=null
  play.textContent=+track.value===rounds?'重播':'播放'
}
function show(r){
  clearRoute()
  track.value=r
  const frame=frames[r-1], events=activity[r-1], labels=keys[view]
  const counts=labels.map(()=>0)
  const known=first.filter(([,t])=>t<=r)
  const direct=known.filter(([, ,src])=>src===-1).length
  const fresh=known.filter(([,t])=>t===r).length
  q('#round').textContent='第 '+r+' 轮'
  q('#phase').textContent=r<at?'通告发布前':r===at?'官方发布':
    view==='service'?'本轮办妥 '+events.completed.length+' 人':
    view==='discussion'?'首次发言 '+frame.firstTalk.size+' 人':'本轮新增获知 '+fresh+' 人'
  const [metric,value]={
    service:['累计申请人数',frame.applicants],
    discussion:['本轮发言人数',frame.active.size],
    reach:['累计获知人数',known.length]
  }[view]
  q('#metric').textContent=metric
  q('#headline').textContent=value
  q('#known-row').hidden=view==='reach'
  q('#source-row').hidden=view!=='reach'
  q('#total').textContent=known.length
  q('#indirect').textContent=known.length-direct+' 人'
  q('#voices').textContent=speakers[r-1]+' 人'
  q('#completed').textContent=completed[r-1]+' 人'
  const story={
    service:'本轮 '+events.applied.length+' 人提交申请'+(frame.retries?'（含 '+frame.retries+' 人重新提交）':'')+'，'+events.completed.length+' 人办妥，'+events.blocked.length+' 人办理受阻。',
    discussion:'本轮 '+frame.firstTalk.size+' 人首次发言，另有 '+(frame.active.size-frame.firstTalk.size)+' 人再次参与讨论。',
    reach:'这一轮有 '+fresh+' 人首次获知，还有 '+(n-known.length)+' 人未收到消息。'
  }
  q('#story').textContent=r<at?'通告尚未发布，居民正在进行日常交流。':
    story[view]+(r===5?'郑凯文算了笔账，每月只省 4 元。':r>at&&!fresh&&view!=='reach'?'本轮没有新增获知。':'')
  edgeLayer.replaceChildren()
  const visibleEdges=view==='reach'?known:known.filter(([,t])=>t===r&&view==='service')
  for(const [id,t,parent] of visibleEdges){
    if(parent===-1)continue
    const [x,y]=positions[parent],[u,v]=positions[id]
    const d='M'+x+' '+y+' Q'+((x+u)/2+(v-y)*.11)+' '+((y+v)/2+(x-u)*.11)+' '+u+' '+v
    edgeLayer.append(svg('path',{d,pathLength:1,opacity:t===r?'.85':'.32',class:t===r?'new':''}))
  }
  dots.forEach((dot,i)=>{
    const item=byId.get(i),entry=item&&item[1]<=r?item:null
    const state=classify(i,entry,frame)
    counts[state]++
    const color=labels[state][1]
    const changed=view==='service'?frame.changed.has(i):view==='discussion'?frame.active.has(i):entry?.[1]===r
    dot.setAttribute('fill',color)
    dot.setAttribute('stroke',changed?color:'#fff')
    dot.setAttribute('stroke-width',changed?1.2:.65)
    dot.setAttribute('r',changed?5.2:3.85)
    // Alternate names to retrigger the ring on consecutive rounds of activity.
    dot.setAttribute('class',changed?(r%2?'pulse':'pulse even'):'')
    dot.style.animationDelay=changed?Math.round(positions[i][0]*.44)+'ms':''
    const title=svg('title',{})
    title.textContent='居民 '+(i+1)+' · '+(!entry?'尚未获知':'第 '+entry[1]+' 轮'+
      (entry[2]===-1?'直接获知':'经居民 '+(entry[2]+1)+' 获知')+' · '+serviceKeys[frame.service[i]][0]+
      (frame.active.has(i)?' · 本轮发言':frame.spoken.has(i)?' · 此前发言':' · 未发言'))
    dot.replaceChildren(title)
  })
  q('#legend').replaceChildren(...labels.map(([label,color],i)=>{
    const item=document.createElement('span')
    item.style.setProperty('--dot',color)
    item.innerHTML='<span class="key"><i></i>'+label+'</span><b>'+counts[i]+'</b>'
    return item
  }))
  plot.setAttribute('aria-label','第 '+r+' 轮，'+labels.map(([name],i)=>name+counts[i]+'人').join('，'))
  track.setAttribute('aria-valuetext','第 '+r+' 轮，累计 '+known.length+' 人获知')
  for(const b of q('#ticks').children)b.setAttribute('aria-current',String(+b.textContent===r))
  if(!timer||r===rounds)pause()
}
for(let i=1;i<=rounds;i++){
  const b=document.createElement('button')
  b.textContent=i
  b.setAttribute('aria-label','查看第 '+i+' 轮')
  b.onclick=()=>{pause();show(i)}
  q('#ticks').appendChild(b)
}
track.oninput=()=>{pause();show(+track.value)}
q('#reset').onclick=()=>{pause();show(1)}
play.onclick=()=>{
  if(timer)return pause()
  if(+track.value===rounds)show(1)
  play.textContent='暂停'
  timer=setInterval(()=>show(+track.value+1),1450)
}
document.addEventListener('visibilitychange',()=>{if(document.hidden)pause()})
show(at)
const screens=[['home','千人实验配置示例'],['network','社区内的传播与居民回复'],['people','第 12 轮 · 选择访谈对象'],['review','第 12 轮 · 传播诊断']]
new IntersectionObserver(([entry],observer)=>{
  if(entry.isIntersecting){entry.target.classList.add('visible');observer.disconnect()}
}).observe(q('.fisher'))
q('#jump').onclick=()=>{pause();show(5);q('#replay').scrollIntoView();track.focus({preventScroll:true})}
const tabs=document.querySelectorAll('[data-screen]')
for(const tab of tabs)tab.onclick=()=>{
  const [name,text]=screens[tab.dataset.screen]
  tabs.forEach(b=>b.setAttribute('aria-pressed',String(b===tab)))
  const photo=q('#screen')
  photo.classList.remove('swap')
  photo.onload=()=>photo.classList.add('swap')
  photo.src=q('#zoom').href=q('#full').href='assets/'+name+'.png'
  q('#screen').alt=q('#shot-title').textContent=text
}
