// A swimming school, independent of the experiment data. Coordinates are in a
// moving frame along the whale's backbone. Arc length stays fixed as it flexes.
;(() => {
  const canvas=document.querySelector('#shoal'), ctx=canvas.getContext('2d')
  const motion=matchMedia('(prefers-reduced-motion: reduce)')
  const toggle=document.querySelector('#motion')
  const {sin,cos,PI}=Math, tau=PI*2
  const clamp=x=>Math.min(1,Math.max(0,x))
  function smooth(x){x=clamp(x);return x*x*(3-2*x)}
  let seed=452
  function rand(){seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/4294967296}

  // One arc, then a long hold. Only time spent in view advances this clock.
  const leap=4.6, crest=1.72, rest=30, period=leap+rest
  // Ease into the rising pose used on the cover, then resume from that pose.
  function leapTime(t){
    if(t<crest)return crest*smooth(t/crest)
    if(t<=crest+rest)return crest
    return crest+(leap-crest)*smooth((t-crest-rest)/(leap-crest))
  }
  const count=100, pivot=45, spine=Array.from({length:count+1},()=>({}))
  function flex(t){
    const phase=t<leap ? smooth(t/leap) : 0
    const stroke=sin(tau*phase), lift=sin(PI*phase)**2
    // The head leads the launch, then the flukes follow as the head turns down.
    const landing=Math.min(0,stroke)**2
    const x=354+42*stroke, y=270-119*lift+36*stroke**2+24*landing
    const pitch=.26+.69*stroke-.33*lift
    const bend=-.38+.95*lift-.49*stroke
    const fluke=-.16+.27*lift-.34*stroke, sweep=.39+.17*lift-.19*stroke
    for(let i=0;i<=count;i++){
      const p=spine[i],u=i/count
      const angle=pitch+bend*smooth((u-.19)/.78)
      p.dx=cos(angle);p.dy=sin(angle)
      // Blunt rostrum, deep chest and a narrow tail stock.
      p.width=8+102*Math.pow(1-(1-u)**6,.55)*(1-smooth((u-.25)/.79)*.94)
    }
    spine[pivot].x=x;spine[pivot].y=y
    for(const dir of [-1,1]){
      for(let i=pivot+dir;i>=0&&i<=count;i+=dir){
        const p=spine[i],prev=spine[i-dir]
        p.x=prev.x+dir*2.55*(p.dx+prev.dx)
        p.y=prev.y+dir*2.55*(p.dy+prev.dy)
      }
    }
    const tail=spine[count], shoulder=spine[36]
    const a=Math.atan2(tail.dy,tail.dx)+fluke*.65
    const b=Math.atan2(shoulder.dy,shoulder.dx)+sweep
    tail.fx=cos(a);tail.fy=sin(a)
    shoulder.fx=cos(b);shoulder.fy=sin(b)
  }
  function body(u,v){
    const k=clamp(u)*count,i=Math.min(count-1,Math.floor(k)),a=spine[i],b=spine[i+1],f=k-i
    const w=(a.width+(b.width-a.width)*f)*v
    return [a.x+(b.x-a.x)*f-w*(a.dy+(b.dy-a.dy)*f),
      a.y+(b.y-a.y)*f+w*(a.dx+(b.dx-a.dx)*f)]
  }
  // Each fin has its own root, chords and span. Flukes fan out from the same joint.
  function point(part,u,v){
    if(part===0)return body(u,v)
    const a=sin(PI*u)
    if(part===1){
      const p=spine[36], x=192*u+v*14*a, y=18*u+32*a*(1+v*.85)
      return [p.x-p.dy*37+x*p.fx-y*p.fy,p.y+p.dx*37+x*p.fy+y*p.fx]
    }
    if(part===2)return body(.526+.197*u+.043*a*(1+v),-.87-a*(.41+.29*v))
    const p=spine[count], side=part===3?-1:1
    const lead=-11+111*u**2.2, trail=52+48*u+13*a
    const x=lead+(trail-lead)*(.5+.5*v), y=side*(109*u+9*v*(1-u))
    return [p.x+x*p.fx-y*p.fy,p.y+x*p.fy+y*p.fx]
  }

  // Cache luminous fish once. All subsequent frames use the same small sprites.
  const sprites=['#49efda','#cbfffc','#ffca65'].map((c,i)=>{
    const img=document.createElement('canvas');img.width=128;img.height=80
    const g=img.getContext('2d')
    g.translate(56,40)
    const halo=g.createRadialGradient(0,0,0,0,0,39)
    halo.addColorStop(0,c+'95');halo.addColorStop(.38,c+'38');halo.addColorStop(1,c+'00')
    g.fillStyle=halo;g.scale(1.19,1);g.fillRect(-40,-40,80,80)
    g.fillStyle=c;g.shadowBlur=5;g.shadowColor=c
    g.fill(new Path2D('M-27 0Q-16 -16 14 -2L29 -10L24 0L29 10L14 2Q-15 16 -27 0'))
    g.fillStyle=i===2?'#fff6c8':'#ddfffb'
    g.fill(new Path2D('M-26 0Q-16 -7 10 -1Q-16 5 -26 0'))
    return img
  })
  // Depth and a moving density field give the school gaps and ragged edges.
  // Fish remain on their own trajectories as the spine bends beneath them.
  const layers=[[3,110],[4,110],[2,48],[0,1180],[1,158]].map(([part,count])=>{
    const fish=Array.from({length:count},()=>{
      const lane=rand()*2-1, depth=rand(), phase=rand()*tau
      const stray=rand()<.15
      return {lane,phase,stray,u:rand(),speed:(.087+rand()*.074)*(part?1.85:1),
        size:3.8+depth**3*14,alpha:.52+.48*rand(),
        color:rand()<.13||Math.abs(lane+.18)<.06?2:rand()<.34?1:0,
        spark:rand()<.39,drift:rand()*.9+.55}
    })
    return {part,fish}
  })
  const dust=Array.from({length:148},()=>[rand()*800,rand()*545,rand()*1.28,rand()*tau])
  const foam=Array.from({length:115},()=>[rand()*2-1,rand(),rand(),rand()])
  let scale=1
  function reset(){
    ctx.setTransform(scale,0,0,scale,0,0)
    ctx.globalAlpha=1
  }
  function line(points,color,width=1){
    ctx.beginPath()
    for(const [x,y] of points)ctx.lineTo(x,y)
    ctx.strokeStyle=color;ctx.lineWidth=width;ctx.stroke()
  }
  function circle(x,y,r,color){
    ctx.beginPath();ctx.arc(x,y,r,0,tau);ctx.fillStyle=color;ctx.fill()
  }
  function light(x,y,r,c){
    const glow=ctx.createRadialGradient(x,y,0,x,y,r)
    glow.addColorStop(0,c);glow.addColorStop(1,c.slice(0,7)+'00')
    ctx.fillStyle=glow;ctx.fillRect(x-r,y-r,2*r,2*r)
  }
  // Sample a fish's wake along its own lane, in the current pose. This avoids
  // smearing the whole whale across the canvas or joining opposite ends of a lane.
  const colors=['#5ef5df','#cafffa','#ffe299']
  function position(part,f,u,wave){
    const v=f.lane+.074*sin(wave+u*9)+.041*cos(wave*1.35-u*14)
    const [x,y]=point(part,u,v)
    const lift=f.stray ? (part?25:53)*(.5+.5*sin(wave*1.6)) : 0
    const r=lift+(part?3:6)
    return [x+r*sin(wave*1.23),y+r*cos(wave),v]
  }
  function wake(part,f,u,wave,x,y,d,alpha){
    const span=Math.min(1-u,f.speed*(.38+.032*d))
    const behind=k=>position(part,f,u+span*k,wave-span*k*f.drift/f.speed)
    const [mx,my]=behind(.5),[tx,ty]=behind(1)
    const dx=tx-x,dy=ty-y
    if(dx*dx+dy*dy<16)return
    const color=colors[f.color]
    ctx.setTransform(scale,0,0,scale,0,0)
    const glow=ctx.createLinearGradient(x,y,tx,ty)
    glow.addColorStop(0,color+'d8')
    glow.addColorStop(.35,color+'62')
    glow.addColorStop(1,color+'00')
    ctx.beginPath()
    ctx.moveTo(x,y)
    ctx.quadraticCurveTo(2*mx-(x+tx)/2,2*my-(y+ty)/2,tx,ty)
    ctx.strokeStyle=glow
    ctx.lineWidth=.48+d*.077
    ctx.globalAlpha=alpha*.85
    ctx.stroke()
    if(d>10){
      ctx.lineWidth*=3.6
      ctx.globalAlpha=alpha*.12
      ctx.stroke()
    }
  }
  function layer({part,fish},flow,eye){
    const bodyLayer=part===0
    for(const f of fish){
      const wave=flow*f.drift+f.phase
      const u=1-(1-f.u+flow*f.speed)%1
      const [px,py,v]=position(part,f,u,wave)
      if(bodyLayer&&(px-eye[0])**2+(py-eye[1])**2<205)continue
      const crest=cos(22*u+4*v+flow*2.8+1.8*sin(v*5-flow))
      const gap=sin(10*v+12*u+2*sin(16*u+flow*1.8)-flow*.8)
      const density=.17+.83*smooth(.57+crest*.41+gap*.36)
      const edge=clamp(Math.min(px,800-px,py,560-py)/25)
      const fade=clamp(Math.min(u,1-u)*(part?16:42))
      const glint=.64+.36*sin(wave*2.7)
      const d=f.size*(bodyLayer?1-.42*smooth((u-.64)/.36):.88)
      const alpha=clamp(f.alpha*fade*edge*density*(.76+.4*glint))
      if(!f.spark||d>8)wake(part,f,u,wave,px,py,d,alpha)
      ctx.globalAlpha=alpha
      if(f.spark){
        const radius=(.75+.102*d)*glint
        ctx.setTransform(scale,0,0,scale,px*scale,py*scale)
        const color=colors[f.color]
        circle(0,0,radius,color)
        if(radius>1.18){
          ctx.globalAlpha*=.16
          circle(0,0,radius*2.2,color)
        }
      }else{
        const [x2,y2]=position(part,f,u+.002,wave-.002*f.drift/f.speed)
        const a=Math.atan2(y2-py,x2-px)+sin(wave*3.2)*.09
        const c=cos(a)*scale*d/58,s=sin(a)*scale*d/58
        ctx.setTransform(c,s,-s,c,px*scale,py*scale)
        ctx.drawImage(sprites[f.color],-56,-40)
      }
    }
    reset()
  }

  function face([x,y],flow){
    // A handful of gold points trace the jaw without closing the silhouette.
    for(let j=0;j<22;j++){
      const u=1-(j/22+flow*.46)%1
      const [px,py]=body(.018+.225*u,.04+.35*sin(u*1.68))
      ctx.globalAlpha=(.54+.4*sin(j*5+flow))*sin(u*PI)
      circle(px,py,1.5,'#ffe495')
    }
    ctx.globalAlpha=1
    light(x,y,23,'#ffca618a')
    circle(x,y,4.6,'#ffe396');circle(x-1.4,y-1.5,2,'#ffffed')
    for(let j=0;j<11;j++){
      const a=j*tau/11+flow*.6
      circle(x+cos(a)*10,y+sin(a)*10,.6+.5*(1+sin(a)),'#ffdc91')
    }
  }

  function water(t){
    // Wake and spray are fixed to the water, so the animal passes through them.
    const tide=smooth((t-.45)/1.1)*smooth((leap-t)/1.2)
    if(!tide)return
    const sea=ctx.createLinearGradient(0,0,800,0)
    sea.addColorStop(0,'#5efeed00');sea.addColorStop(.46,'#75fff7');sea.addColorStop(.8,'#52efe4');sea.addColorStop(1,'#5efeed00')
    for(let k=0;k<10;k++){
      const l=[]
      for(let i=0;i<=100;i++){
        const x=i*8
        l.push([x,390+k*k*.82+(6+k)*sin(x*.016+t*2.8+k*.5)+5*sin(x*.04-t*2+k*.1)])
      }
      ctx.globalAlpha=tide*(k ? .17:.47)*(1-k/11)
      line(l,sea,k ? .85:1.4)
    }
    ctx.globalAlpha=1
    for(const [start,cx,strength] of [[1.22,638,.93],[2.94,146,.91]]){
      const age=t-start
      if(age<0||age>1.95)continue
      ctx.globalAlpha=tide*(1-age/1.95)**2*smooth(age/.16)
      light(cx,390,96*strength,'#6affea64')
      for(let k=0;k<3;k++){
        const r=age*130+22*k
        ctx.strokeStyle='#a4fff1a3';ctx.lineWidth=1.7-k*.4
        ctx.beginPath();ctx.ellipse(cx,397,r,.1*r,0,0,tau);ctx.stroke()
      }
      for(const [dx,h,z,m] of foam){
        const dt=age-m*.26
        if(dt<0)continue
        const vx=dx*(70+z*155)*strength,vy=(108+340*h)*strength
        const x=cx+dx*44+vx*dt,y=398-dt*(vy-365*dt)
        if(y>398)continue
        ctx.globalAlpha=tide*clamp((398-y)/22)*clamp(Math.min(x,800-x)/56)*(.46+.54*m)
        const color=z<.16?'#ffe199':'#affff3'
        circle(x,y,.75+1.9*z,color)
        if(z>.66)line([[x,y],[x-vx*.025,y+(vy-730*dt)*.025]],color,.75)
      }
      ctx.globalAlpha=1
    }
  }

  function draw(time){
    // Finish the entire opening breach before returning to the cover pose.
    const elapsed=Math.max(0,time-leap)
    const t=time<leap ? time : leapTime(elapsed%period)
    // Integrate a gentle speed-up during the jump without restarting the school.
    const arc=Math.min(t,leap)
    const cycles=time<leap ? 0 : 1+Math.floor(elapsed/period)
    const extra=cycles*leap+arc-sin(tau*arc/leap)*leap/tau
    const flow=.59*time+.27*extra
    flex(t)
    reset()
    ctx.clearRect(0,0,800,560)
    light(spine[39].x,spine[39].y,233,'#159f9429')
    for(const [x,y,r,z] of dust){
      const u=(x+time*(10+r*10))%800
      ctx.globalAlpha=(.36+.28*sin(time+z))*clamp(Math.min(u,800-u)/76)
      circle(u,y+sin(z+time*.55)*11,r,z>5?'#ffe5ae':'#95ffec')
    }
    ctx.globalAlpha=1
    const eye=body(.268,.225)
    for(const l of layers)layer(l,flow,eye)
    face(eye,flow)
    water(t)
  }

  // Start on first view. A slower tempo honours reduced motion without requiring a click.
  let visible=false, paused=false, id, last=0, time=0
  function frame(now){
    const moving=time<leap||leapTime((time-leap)%period)!==crest
    if(now-last>=(moving?15:31)){
      time+=Math.min(85,now-last)/1000*(motion.matches ? .68 : 1)
      last=now
      draw(time)
    }
    id=requestAnimationFrame(frame)
  }
  function sync(){
    cancelAnimationFrame(id)
    toggle.textContent=paused?'继续鱼群动画':'暂停鱼群动画'
    toggle.classList.toggle('paused',paused)
    if(visible&&!paused&&!document.hidden){last=performance.now();id=requestAnimationFrame(frame)}
  }
  new ResizeObserver(()=>{
    scale=Math.min(2.5,Math.max(1,canvas.clientWidth*devicePixelRatio/800))
    canvas.width=Math.round(800*scale);canvas.height=Math.round(560*scale);draw(time)
  }).observe(canvas)
  new IntersectionObserver(([e])=>{visible=e.isIntersecting;sync()}).observe(canvas)
  toggle.onclick=()=>{paused=!paused;sync()}
  document.addEventListener('visibilitychange',sync)
})()
