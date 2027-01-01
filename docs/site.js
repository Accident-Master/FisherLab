'use strict'
const q=s=>document.querySelector(s)
const track=q('#time'),play=q('#play'),plot=q('#spread')
const svg=(tag,attrs)=>{
  const el=document.createElementNS(plot.namespaceURI,tag)
  for(const [name,v] of Object.entries(attrs))el.setAttribute(name,v)
  return el
}
const {first,n,rounds,at,speakers,completed}=sample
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
    route.textContent='居民 '+(i+1)+' · '+(!hops.length?'尚未获知':
      '第 '+byId.get(i)[1]+' 轮'+(hops.length===1?'直接获知':'经居民 '+(hops[1]+1)+' 获知 · 转述 '+(hops.length-1)+' 次'))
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
  const known=first.filter(([,t])=>t<=r)
  const direct=known.filter(([, ,src])=>src===-1).length
  const fresh=known.filter(([,t])=>t===r).length
  q('#round').textContent='第 '+r+' 轮'
  q('#phase').textContent=r<at?'通告发布前':r===at?'官方发布':r===rounds?'观察截止':'居民间传播'
  q('#total').textContent=known.length
  q('#indirect').textContent=known.length-direct+' 人'
  q('#voices').textContent=speakers[r-1]+' 人'
  q('#completed').textContent=completed[r-1]+' 人'
  q('#story').textContent=r<at?'居民正在进行日常交流。通告尚未发布。':
    r===at?'金色节点是第一批收到通告的居民。获知、发言和购买是三个不同的选择。':
    '这一轮有 '+fresh+' 人首次获知。'+(r===rounds?'观察结束时，仍有 '+(n-known.length)+' 人尚未收到消息。':r===5?'郑凯文给徐知夏回了一笔账，每月只省 4 元。':'点选居民，查看消息经过了几次转述。')
  edgeLayer.replaceChildren()
  for(const [id,t,parent] of known){
    if(parent===-1)continue
    const [x,y]=positions[parent],[u,v]=positions[id]
    const d='M'+x+' '+y+' Q'+((x+u)/2+(v-y)*.11)+' '+((y+v)/2+(x-u)*.11)+' '+u+' '+v
    edgeLayer.append(svg('path',{d,pathLength:1,opacity:t===r?'.85':'.32',class:t===r?'new':''}))
  }
  dots.forEach((dot,i)=>{
    const item=byId.get(i),entry=item&&item[1]<=r?item:null
    const color=!entry?'#c5d7d3':entry[2]===-1?'#de9138':'#087969'
    dot.setAttribute('fill',color)
    dot.setAttribute('stroke',entry?.[1]===r?'#ffedcd':'#fff')
    dot.setAttribute('stroke-width',entry?.[1]===r?1.6:.65)
    dot.setAttribute('r',entry?.[1]===r?5.5:4.1)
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
