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

  // Equally spaced poses: centre x/y, head pitch, bend, fluke pitch, flipper sweep.
  // The nose breaks the surface first. The tail completes the stroke on re-entry.
  const poses=[
    [354,253, .39,-.42,-.24, .40],
    [349,272, .02,-.29,-.52, .53],
    [358,345,-.21, .44, .12, .22],
    [378,330, .34,-.42, .44, .06],
    [399,237, .73,-.41,-.12, .24],
    [362,146, .12, .48, .23, .67],
    [316,188,-.47, .90, .32, .72],
    [291,331,-.57, .31,-.41, .31],
    [305,364,-.05,-.66,-.78, .08],
    [328,317, .37,-.66,-.11, .24],
    [341,262, .29, .08, .24, .54],
    [331,250,-.04, .16,-.12, .41],
    [339,274,-.09,-.24,-.48, .16],
    [352,290, .18,-.40,-.03, .30]
  ]
  const beat=.72, period=poses.length*beat
  function pose(t){
    const frame=t/beat, i=Math.floor(frame), f=frame-i
    const at=j=>poses[(i+j+poses.length)%poses.length]
    const a=at(-1),b=at(0),c=at(1),d=at(2)
    return b.map((v,j)=>v+f*.5*(c[j]-a[j]+f*(2*a[j]-5*v+4*c[j]-d[j]+f*(3*(v-c[j])+d[j]-a[j]))))
  }

  const count=100, pivot=45, spine=Array.from({length:count+1},()=>({}))
  function flex(t){
    const [x,y,pitch,bend,fluke,sweep]=pose(t)
    for(let i=0;i<=count;i++){
      const p=spine[i],u=i/count
      const angle=pitch+bend*smooth((u-.19)/.78)+.22*u*u*sin(tau*(3*t/period-.89*u))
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
    g.fillStyle=halo;g.scale(1.4,1);g.fillRect(-40,-40,80,80)
    g.fillStyle=c;g.shadowBlur=7;g.shadowColor=c
    g.fill(new Path2D('M-27 0Q-16 -16 14 -2L29 -10L24 0L29 10L14 2Q-15 16 -27 0'))
    g.fillStyle=i===2?'#fff6c8':'#ddfffb'
    g.fill(new Path2D('M-26 0Q-16 -7 10 -1Q-16 5 -26 0'))
    return img
  })
  const layers=[[3,11,10],[4,11,10],[2,6,7],[0,33,32],[1,10,13]].map(([part,rows,cols])=>{
    const fish=[],lanes=[]
    for(let row=0;row<rows;row++){
      const lane=(row+.5)*2/rows-1
      const gold=part===0?(row===13||row===14||row===28):row===1
      lanes.push({lane,gold,offset:rand()})
      const speed=(.055+rand()*.047)*(part?2:1)
      for(let j=0;j<cols;j++)fish.push({lane:lane+(rand()-.5)*1.4/rows,
        u:(j+rand()*.85)/cols,speed,size:4+rand()**2*14,alpha:.43+rand()*.56,
        color:gold||rand()<.043?2:rand()<.32?1:0,phase:rand()*tau})
    }
    return {part,lanes,fish}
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
  function layer({part,lanes,fish},t,flow,eye){
    // Occlusion makes the near flipper readable as it sweeps across the body.
    const edge=[]
    for(let i=0;i<=48;i++)edge.push(point(part,i/48,-1))
    for(let i=48;i>=0;i--)edge.push(point(part,i/48,1))
    line(edge,part===1?'#b1fff373':'#6afce638',1.15)
    ctx.fillStyle=part===1?'#073e41da':'#12daca0e';ctx.fill()
    for(const {lane,gold,offset} of lanes){
      const trace=[],length=part?24:56
      for(let j=0;j<=length;j++)trace.push(point(part,j/length,lane))
      line(trace,gold?'#ffcc6540':'#64fce718',.8)
      const head=1-(offset+flow*(part ? .31:.19))%1
      const start=Math.floor(head*length),end=Math.min(length,start+Math.ceil(length*.2))
      if(end>start){
        const shine=ctx.createLinearGradient(...trace[start],...trace[end])
        shine.addColorStop(0,gold?'#ffdc8ebf':'#93fff599')
        shine.addColorStop(1,'#93fff500')
        ctx.globalAlpha=clamp(Math.min(head,1-head)*10)
        line(trace.slice(start,end+1),shine,1.25)
        ctx.globalAlpha=1
      }
    }
    for(const f of fish){
      const u=1-(1-f.u+flow*f.speed)%1, v=f.lane+.014*sin(f.phase+t*2)
      const [x,y]=point(part,u,v), [x2,y2]=point(part,u+.002,v)
      if(!part&&(x-eye[0])**2+(y-eye[1])**2<240)continue
      const a=Math.atan2(y2-y,x2-x)+sin(f.phase+t*5)*.09
      const d=f.size*(.95+.1*sin(f.phase+t*1.4))*(part ? .78:1-.39*smooth((u-.63)/.37))
      ctx.globalAlpha=f.alpha*clamp(Math.min(u,1-u)*(part?13:35))*(1-.3*sin(7*u+t*1.4)**8)
      const c=cos(a)*scale*d/60,s=sin(a)*scale*d/60
      ctx.setTransform(c,s,-s,c,x*scale,y*scale)
      ctx.drawImage(sprites[f.color],-56,-40)
    }
    reset()
  }
  function face([x,y]){
    // Jaw and throat grooves move with the same local normals as the school.
    for(let j=0;j<5;j++){
      const ridge=[]
      for(let i=0;i<=32;i++){
        const s=i/32
        ridge.push(body(.013+j*.012+s*(.232+.033*j),.04+j*.106+(.36+j*.027)*sin(s*1.68)))
      }
      line(ridge,j?'#c6fff960':'#ffdf9dbe',j ? .9:1.55)
    }
    circle(x,y,12,'#053537')
    light(x,y,29,'#ffca618a')
    circle(x,y,5,'#ffe396');circle(x-1.4,y-1.5,2,'#ffffed')
    ctx.strokeStyle='#ffe19c';ctx.lineWidth=1.3
    ctx.beginPath();ctx.arc(x,y,11.2,0,tau);ctx.stroke()
  }

  function water(t){
    // Wake and spray are fixed to the water, so the animal passes through them.
    const tide=smooth((t-1.35)/1.1)*smooth((7.2-t)/1.2)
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
    for(const [start,cx,strength] of [[1.55,177,.87],[2.22,376,.78],[2.98,616,1],[4.69,131,1],[5.24,320,.8]]){
      const age=t-start
      if(age<0||age>1.95)continue
      ctx.globalAlpha=(1-age/1.95)**2*smooth(age/.16)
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
        ctx.globalAlpha=clamp((398-y)/22)*clamp(Math.min(x,800-x)/56)*(.46+.54*m)
        const color=z<.16?'#ffe199':'#affff3'
        circle(x,y,.75+1.9*z,color)
        if(z>.66)line([[x,y],[x-vx*.025,y+(vy-730*dt)*.025]],color,.75)
      }
      ctx.globalAlpha=1
    }
  }

  function draw(time){
    const t=time%period
    // Advance each lane continuously even when the pose cycle wraps.
    const flow=time+.32*(1-cos(tau*t/period))+.34*(1-cos(tau*2*t/period))
    flex(t)
    reset()
    ctx.clearRect(0,0,800,560)
    light(spine[39].x,spine[39].y,233,'#159f9429')
    for(let k=0;k<8;k++){
      ctx.beginPath()
      ctx.moveTo(3,390+12*k)
      ctx.bezierCurveTo(250,350+16*k+40*sin(time*.4+k*.14),520,50-10*k,810,88+k*14+26*sin(time*.6))
      ctx.strokeStyle='rgba(104,234,220,.075)';ctx.lineWidth=.8;ctx.stroke()
    }
    for(const [x,y,r,z] of dust){
      const u=(x+time*(10+r*10))%800
      ctx.globalAlpha=(.36+.28*sin(time+z))*clamp(Math.min(u,800-u)/76)
      circle(u,y+sin(z+time*.55)*11,r,z>5?'#ffe5ae':'#95ffec')
    }
    ctx.globalAlpha=1
    const eye=body(.268,.225)
    for(const l of layers)layer(l,time,flow,eye)
    face(eye)
    water(t)
  }

  // Start on first view. A slower tempo honours reduced motion without requiring a click.
  let visible=false, paused=false, id, last=0, time=0
  function frame(now){
    if(now-last>=15){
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
