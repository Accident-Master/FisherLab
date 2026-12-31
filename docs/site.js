'use strict'
const q=s=>document.querySelector(s)
const track=q('#time'),play=q('#play'),plot=q('#spread')
const svg=(tag,attrs)=>{
  const el=document.createElementNS(plot.namespaceURI,tag)
  for(const [name,v] of Object.entries(attrs))el.setAttribute(name,v)
  return el
}
const {first,n,rounds,at,speakers}=sample
const positions=Array.from({length:n},(_,i)=>{
  const rad=Math.sqrt((i+.45)/n)
  const angle=i*2.399963+1.5
  return [315+rad*295*Math.cos(angle),174+rad*151*Math.sin(angle)]
})
const edgeLayer=plot.appendChild(svg('g',{}))
const dots=positions.map(([cx,cy])=>plot.appendChild(svg('circle',{cx,cy,r:8})))
let timer
function pause(){
  clearInterval(timer)
  timer=null
  play.textContent=+track.value===rounds?'重播':'播放'
}
function show(r){
  track.value=r
  const known=first.filter(([,t])=>t<=r)
  const direct=known.filter(([, ,src])=>src===-1).length
  const fresh=known.filter(([,t])=>t===r).length
  q('#round').textContent='第 '+r+' 轮'
  q('#phase').textContent=r<at?'通告发布前':r===at?'官方发布':r===rounds?'观察截止':'居民间传播'
  q('#total').textContent=known.length
  q('#indirect').textContent=known.length-direct+' 人'
  q('#voices').textContent=speakers[r-1]+' 人'
  q('#story').textContent=r<at?'居民正在进行日常交流。通告尚未发布，所有人都未获知。':
    r===at?'金色节点是第一批收到通告的居民。获知、发言和购买是三个不同的选择。':
    '这一轮有 '+fresh+' 人首次获知。'+(r===rounds?'观察结束时，仍有 '+(n-known.length)+' 人尚未收到消息。':'想知道某位居民从谁那里得知消息？将鼠标移到节点上。')
  edgeLayer.replaceChildren()
  for(const [id,t,parent] of known){
    if(parent===-1)continue
    const [x,y]=positions[parent],[u,v]=positions[id]
    const d='M'+x+' '+y+' Q'+((x+u)/2+(v-y)*.11)+' '+((y+v)/2+(x-u)*.11)+' '+u+' '+v
    edgeLayer.append(svg('path',{d,opacity:t===r?'.85':'.32',class:t===r?'new':''}))
  }
  dots.forEach((dot,i)=>{
    const entry=known.find(x=>x[0]===i)
    const color=!entry?'#c5d7d3':entry[2]===-1?'#de9138':'#087969'
    dot.setAttribute('fill',color)
    dot.setAttribute('stroke',entry?.[1]===r?'#ffedcd':'#fff')
    dot.setAttribute('stroke-width',entry?.[1]===r?4:2)
    dot.setAttribute('r',entry?.[1]===r?11:8.5)
    const title=svg('title',{})
    title.textContent='居民 '+(i+1)+' · '+(!entry?'尚未获知':'第 '+entry[1]+' 轮'+(entry[2]===-1?'直接获知':'经居民 '+(entry[2]+1)+' 获知'))
    dot.replaceChildren(title)
  })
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
const screens=[['home','新建实验'],['network','社会推演与居民动态'],['review','实验复盘与传播诊断']]
const tabs=document.querySelectorAll('[data-screen]')
for(const tab of tabs)tab.onclick=()=>{
  const [name,text]=screens[tab.dataset.screen]
  tabs.forEach(b=>b.setAttribute('aria-pressed',String(b===tab)))
  q('#screen').src=q('#full').href='assets/'+name+'.png'
  q('#screen').alt=q('#shot-title').textContent=text
}
