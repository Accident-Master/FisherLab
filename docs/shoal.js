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

  // Follow the chest through the arc. Columns: x, y, pitch, stroke, scale, yaw.
  // Keep the camera moving forward over the crest, then bank into the recovery.
  const path=[
    [318, 179,  0.660,  0.000,  1.000,  0.000],
    [359, 211,  0.490, -0.120,  0.940,  0.290],
    [402, 288,  0.060, -0.330,  0.835,  0.560],
    [428, 358, -0.180, -0.220,  0.775,  0.630],
    [402, 421, -0.030,  0.400,  0.790,  0.630],
    [366, 358,  0.550, -0.660,  0.850,  0.510],
    [341, 211,  0.940, -0.890,  0.930,  0.360],
    [318, 164,  0.830, -0.480,  0.970,  0.250],
    [291, 140,  0.600, -0.230,  1.000,  0.130],
    [255, 147,  0.290,  0.060,  1.010,  0.000],
    [237, 205, -0.100,  0.280,  1.000,  0.040],
    [209, 304, -0.480,  0.420,  0.990,  0.240],
    [192, 402, -0.620,  0.300,  0.970,  0.420],
    [207, 429, -0.330, -0.180,  0.940,  0.570],
    [248, 400,  0.070, -0.580,  0.930,  0.620],
    [281, 337,  0.390, -0.220,  0.930,  0.550],
    [304, 258,  0.610,  0.120,  0.960,  0.370],
    [315, 201,  0.690, -0.030,  0.990,  0.170],
    [318, 179,  0.660,  0.000,  1.000,  0.000]
  ]
  const beat=.4, flukeDelay=.64, leap=(path.length+1)*beat+flukeDelay, rest=30, period=leap+rest
  const count=100, spine=Array.from({length:count+1},()=>({}))
  // Clamped cubic spline with a smooth departure and arrival at the held pose.
  function track(t,j){
    const k=t/beat-1, i=Math.floor(k), f=k-i, g=1-f
    const at=n=>path[Math.max(0,Math.min(path.length-1,i+n))][j]
    return (g**3*at(-1)+(4-6*f*f+3*f**3)*at(0)+(4-6*g*g+3*g**3)*at(1)+f**3*at(2))/6
  }
  function flex(t){
    const x=track(t,0), y=track(t,1), pitch=track(t,2)
    const size=track(t,4), yaw=track(t,5), side=cos(yaw)
    // A stiff forebody and a travelling stroke down the flexible tail stock.
    for(let i=0;i<=count;i++){
      const u=i/count, p=spine[i]
      const lag=smooth((u-.26)/.74)
      const drive=track(t-.45*lag,3)
      const angle=pitch+.75*(track(t-.52*lag,2)-pitch)
        -.17*smooth((u-.19)/.78)+drive*lag
      p.dx=side*cos(angle);p.dy=sin(angle)
      p.nx=-side*sin(angle);p.ny=cos(angle)
      p.width=size*(8+102*Math.pow(1-(1-u)**6,.55)*(1-smooth((u-.25)/.79)*.94))
      if(i===0){p.x=0;p.y=0;continue}
      const prev=spine[i-1]
      p.x=prev.x+2.55*size*(p.dx+prev.dx)
      p.y=prev.y+2.55*size*(p.dy+prev.dy)
    }
    const ox=x-spine[30].x, oy=y-spine[30].y
    for(const p of spine){p.x+=ox;p.y+=oy}
    const tail=spine[count], shoulder=spine[36]
    const a=Math.atan2(tail.dy,tail.ny)-.19+.57*(track(t-flukeDelay,3)-track(t-.35,3))
    const b=Math.atan2(shoulder.dy,shoulder.ny)+.4+.27*sin(yaw)+.32*(track(t-.38,2)-pitch)
    tail.fx=size*side*cos(a);tail.fy=size*sin(a)
    // Rotate the flukes as the animal banks. Their tips lag the joint.
    const bank=1.03*yaw-.24*track(t-.32,3)
    tail.sx=size*(-side*sin(a)*cos(bank)+sin(yaw)*sin(bank))
    tail.sy=size*cos(a)*cos(bank)
    tail.curl=24*(track(t-.45,3)-track(t-flukeDelay,3))
    shoulder.fx=size*side*cos(b);shoulder.fy=size*sin(b)
    shoulder.size=size
    shoulder.reach=1-.28*sin(yaw)
    shoulder.fan=1+.46*sin(yaw)
  }
  function body(u,v){
    const k=clamp(u)*count,i=Math.min(count-1,Math.floor(k)),a=spine[i],b=spine[i+1],f=k-i
    const w=(a.width+(b.width-a.width)*f)*v
    return [a.x+(b.x-a.x)*f+w*(a.nx+(b.nx-a.nx)*f),
      a.y+(b.y-a.y)*f+w*(a.ny+(b.ny-a.ny)*f)]
  }
  // Each fin has its own root, chords and span. Flukes fan out from the same joint.
  function point(part,u,v){
    if(part===0)return body(u,v)
    const a=sin(PI*u)
    if(part===1){
      const p=spine[36], x=192*p.reach*u+v*14*a, y=18*u+32*p.fan*a*(1+v*.85)
      return [p.x+p.nx*37*p.size+x*p.fx-y*p.fy,p.y+p.ny*37*p.size+x*p.fy+y*p.fx]
    }
    if(part===2)return body(.526+.197*u+.043*a*(1+v),-.87-a*(.41+.29*v))
    const p=spine[count], side=part===3?-1:1
    const lead=-11+111*u**2.2, trail=52+48*u+13*a
    const x=lead+(trail-lead)*(.5+.5*v), y=side*(109*u+9*v*(1-u))+p.curl*u*u
    return [p.x+x*p.fx+y*p.sx,p.y+x*p.fy+y*p.sy]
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

  // Spray peels off the trailing flukes as they clear the surface.
  const drops=Array.from({length:44},(_,i)=>{
    const start=2.59+.42*rand()
    flex(start)
    const [x,y]=point(3+i%2,.26+.73*rand(),.85)
    return {x,y,start,vx:18+rand()*81,vy:42+rand()*115,r:.5+rand()*1.2}
  })
  function water(t){
    // Wake and spray are fixed to the water, so the animal passes through them.
    const tide=smooth((t-1.05)/1.15)*smooth((7.7-t)/1.45)
    if(!tide)return
    // Let the belly recede below the surface on entry.
    const depth=ctx.createLinearGradient(0,385,0,560)
    depth.addColorStop(0,'#05353700');depth.addColorStop(.44,'#0535375a')
    depth.addColorStop(1,'#05353700')
    ctx.globalAlpha=tide;ctx.fillStyle=depth;ctx.fillRect(0,385,800,175)
    for(const {x,y,start,vx,vy,r} of drops){
      const age=t-start
      if(age<=0||age>=.86)continue
      const px=x+age*vx,py=y+age*(345*age-vy)
      ctx.globalAlpha=.79*smooth(age/.1)*smooth((.86-age)/.45)*smooth((398-py)/24)
      line([[px,py],[px-vx*.018,py-(690*age-vy)*.018]],'#a3fff1',r)
    }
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
    for(const [start,contact,strength] of [[2.03,349,.53],[2.31,619,1.04],[4.79,97,1.03],[5.16,255,.68]]){
      const age=t-start
      if(age<0||age>1.95)continue
      const cx=contact+age*(start>4?88:36)
      ctx.globalAlpha=tide*(1-age/1.95)**2*smooth(age/.16)
      light(cx,390,96*strength,'#6affea64')
      for(let k=0;k<3;k++){
        const r=age*130+22*k
        ctx.strokeStyle='#a4fff1a3';ctx.lineWidth=1.25-k*.33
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
    const t=Math.min(time%period,leap)
    // Integrate the extra flow from the kick and re-entry across every cycle.
    const boost=1.4*Math.floor(time/period)+smooth((t-1.91)/1.25)+.4*smooth((t-4.23)/1.42)
    const flow=.59*time+.48*boost
    flex(t)
    reset()
    ctx.clearRect(0,0,800,560)
    light(spine[39].x,spine[39].y,233,'#159f9429')
    // Parallax keeps the forward current visible when the camera catches up.
    const travel=2*Math.floor(time/period)+smooth(t/2)+smooth((t-4.5)/3.45)
    for(const [x,y,r,z] of dust){
      const u=(x+time*(10+r*10)+travel*(62+r*85))%800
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
  // Open on the approach. Subsequent breaches flow from the held pose.
  let visible=false, paused=false, id, last=0, time=1.47
  function frame(now){
    const moving=time%period<leap
    if(now>last&&(moving||now-last>=31)){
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
