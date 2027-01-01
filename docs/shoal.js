// The school follows continuous streamlines. Its members are decorative, not observations.
;(() => {
  const canvas=document.querySelector('#shoal'), ctx=canvas.getContext('2d')
  const motion=matchMedia('(prefers-reduced-motion: reduce)')
  const toggle=document.querySelector('#motion')
  const {sin,cos,PI}=Math, tau=PI*2
  let seed=452
  function rand(){seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/4294967296}
  const school=[], streams=[], dust=[]
  // u runs from the nose to the tips of the forked tail.
  function streamline(u,v,t,fin=0){
    const wave=sin(t*1.32-u*6), sway=u*u*wave
    const core=262+42*sin(u*6.4-1.05)+15*sway
    const h=8+125*Math.pow(Math.max(0,sin(u*PI)),.73)*(1.18-.67*u)
    if(fin){
      const a=sin(PI*u)
      if(fin===1)return [208+234*u+39*v*a,189+51*u-86*a*(1-v*.8)+4*wave]
      if(fin===2)return [244+144*u+40*v*a,326+120*u-8*u*u-74*v*a+6*wave]
      return [365+110*u+25*v*a,339+38*u-52*v*a+7*wave]
    }
    if(u<.73){
      const r=u/.73
      return [76+501*r+7*v*v,core+v*h+6*sin(9*u+v*3-t)*sin(PI*r)]
    }
    const a=(u-.73)/.27, side=v>0?1:-1
    const base=262+42*sin(.73*6.4-1.05)+v*(8+125*Math.pow(sin(.73*PI),.73)*(1.18-.67*.73))
    return [577+7*v*v+164*a-98*(1-Math.abs(v))*a*a+16*sway*a,
      base+side*(105*a*a*(.19+.81*Math.abs(v)))+21*a+15*sway]
  }
  for(const [fin,count,cols] of [[0,34,35],[1,8,11],[2,7,9],[3,4,6]]){
    for(let i=0;i<count;i++){
      const v=(i+.5)/count*2-1, gold=fin===0?(i===11||i===12||i===13||i===28):i===1
      const lane=fin?v*.5+.5:v
      const speed=(.036+rand()*.039)*(fin?2:1)
      streams.push({fin,lane,gold})
      for(let j=0;j<cols;j++)school.push({fin,lane:lane+(rand()-.5)*1.25/count,
        u:(j+rand()*.85)/cols, speed,size:3.4+rand()**3*15,alpha:.39+rand()*.61,
        color:gold||rand()<.048?2:rand()<.32?1:0, phase:rand()*tau})
    }
  }
  for(let i=0;i<170;i++)dust.push([rand()*800,rand()*545,rand()*1.35,rand()*tau])
  const sprites=['#41ecd7','#c1fffa','#ffce76'].map(c=>{
    const img=document.createElement('canvas');img.width=144;img.height=88
    const g=img.getContext('2d')
    g.translate(60,44)
    const halo=g.createRadialGradient(0,0,0,0,0,43)
    halo.addColorStop(0,c+'90');halo.addColorStop(.38,c+'30');halo.addColorStop(1,c+'00')
    g.fillStyle=halo;g.scale(1.38,1);g.fillRect(-44,-44,96,88)
    g.fillStyle=c;g.shadowBlur=8;g.shadowColor=c
    g.fill(new Path2D('M-27 0Q-16 -15 14 -2L28 -9L24 0L28 9L14 2Q-15 15 -27 0'))
    g.fillStyle=c==='#ffce76'?'#fff4ba':'#ddfffb'
    g.fill(new Path2D('M-26 0Q-16 -7 10 -1Q-16 5 -26 0'))
    return img
  })
  let scale=1
  function draw(t){
    ctx.setTransform(scale,0,0,scale,0,0)
    ctx.clearRect(0,0,800,560)
    ctx.lineWidth=.8
    for(let k=0;k<9;k++){
      ctx.beginPath()
      ctx.moveTo(3,382+13*k)
      ctx.bezierCurveTo(250,350+16*k+40*sin(t*.4+k*.14),520,50-10*k,810,88+k*14+26*sin(t*.6))
      ctx.strokeStyle='rgba(104,234,220,.07)';ctx.stroke()
    }
    for(const [x,y,r,z] of dust){
      ctx.fillStyle=z>5?'#ffe5ae':'#95ffec'
      ctx.globalAlpha=(.35+.26*sin(t+z))*Math.min(1,x/75)
      ctx.beginPath();ctx.arc((x+800-(t*8)%800)%800,y+sin(z+t*.4)*9,r,0,tau);ctx.fill()
    }
    ctx.globalAlpha=1
    for(const {fin,lane,gold} of streams){
      ctx.beginPath()
      for(let j=0;j<=80;j++)ctx.lineTo(...streamline(j/80,lane,t,fin))
      ctx.strokeStyle=gold?'#f7c66b35':'#65fce714';ctx.stroke()
      if(!fin){
        const lead=((lane*2.3+3-t*.14)%1+1)%1
        const start=streamline(lead,lane,t),end=streamline(Math.min(1,lead+.16),lane,t)
        const shine=ctx.createLinearGradient(...start,...end)
        shine.addColorStop(0,gold?'#ffe8a3c0':'#83fff2a0')
        shine.addColorStop(1,'transparent')
        ctx.beginPath()
        for(let j=0;j<17&&lead+j*.01<=1;j++)ctx.lineTo(...streamline(lead+j*.01,lane,t))
        ctx.globalAlpha=Math.min(1,lead*8,(1-lead)*8)
        ctx.strokeStyle=shine;ctx.stroke();ctx.globalAlpha=1
      }
    }
    for(const f of school){
      const u=((f.u-t*f.speed)%1+1)%1
      const v=f.lane+.013*sin(f.phase+t*2)
      const [x,y]=streamline(u,v,t,f.fin)
      const [x2,y2]=streamline(u+.002,v,t,f.fin)
      const eye=Math.hypot(x-167,y-233)
      if(eye<18)continue
      const a=Math.atan2(y2-y,x2-x)+sin(f.phase+t*4)*.085
      const d=f.size*(.91+.12*sin(f.phase+t*1.4))*(f.fin ? .84 : 1)
      ctx.globalAlpha=f.alpha*Math.min(1,u*24,(1-u)*15)*(1-.38*Math.pow(sin(7*u+t*1.4),8))
      const c=cos(a)*scale*d/52,s=sin(a)*scale*d/52
      ctx.setTransform(c,s,-s,c,x*scale,y*scale)
      ctx.drawImage(sprites[f.color],-60,-44)
    }
    ctx.setTransform(scale,0,0,scale,0,0);ctx.globalAlpha=1
    const eye=ctx.createRadialGradient(167,233,2,167,233,28)
    eye.addColorStop(0,'#fff3b0');eye.addColorStop(.16,'#ffdd79');eye.addColorStop(.23,'#ffe19440');eye.addColorStop(1,'#ffb24600')
    ctx.fillStyle=eye;ctx.fillRect(137,203,60,60)
    ctx.beginPath();ctx.arc(167,233,13,0,tau);ctx.strokeStyle='#ffd98b';ctx.lineWidth=1.5;ctx.stroke()
  }
  let visible=false, paused=motion.matches, id, last=0, time=0
  function frame(now){
    if(now-last>=32){
      time+=Math.min(70,now-last)/1000;last=now;draw(time)
    }
    id=requestAnimationFrame(frame)
  }
  function sync(){
    cancelAnimationFrame(id)
    toggle.textContent=paused?'播放鱼群动画':'暂停鱼群动画'
    toggle.classList.toggle('paused',paused)
    if(visible&&!paused&&!document.hidden){last=performance.now();id=requestAnimationFrame(frame)}
  }
  new ResizeObserver(()=>{
    scale=Math.min(2.5,Math.max(1,canvas.clientWidth*devicePixelRatio/800))
    canvas.width=Math.round(800*scale);canvas.height=Math.round(560*scale);draw(time)
  }).observe(canvas)
  new IntersectionObserver(([e])=>{visible=e.isIntersecting;sync()}).observe(canvas)
  toggle.onclick=()=>{paused=!paused;sync()}
  motion.addEventListener('change',()=>{paused=motion.matches;sync()})
  document.addEventListener('visibilitychange',sync)
})()
