export function progress(T,H,V,D=0,N=0){
 T=Math.max(1,T);H=Math.min(T,Math.max(0,H));V=Math.min(H,Math.max(0,V))
 const done=100*H/T,part=N>0?Math.max(0,Math.min(1,D/N)):0
 return {done,temp:H===T?100:Math.min(99.99,100*(H+part)/T),label:V<H?'回看第 '+V+' 轮 · 最新 '+H+'/'+T:H+' / '+T}
}
export function water(canvas,slot){
 const reduced=matchMedia('(prefers-reduced-motion: reduce)')
 slot.innerHTML='<svg viewBox="0 0 220 94"><defs><clipPath id="above"><rect width="220" height="76"/></clipPath></defs><path d="M4 76Q42 72 78 76T150 76T216 76" fill="none" stroke="#96c7bb"/><g fill="none" stroke="#419e90"><ellipse/><ellipse/></g><g clip-path="url(#above)"><g class="swimmer" fill="#08796c"><g transform="translate(26,0) rotate(180) translate(0,-25)"><path class="body" d="M10 26Q24 9 43 21Q32 38 10 26"/><path class="tail" d="M43 21L52 11L53 27Z" fill="#46a797"/><circle cx="17" cy="24" r="1.6" fill="white"/></g></g></g></svg>'
 const fish=slot.querySelector('.swimmer'),tail=slot.querySelector('.tail'),rings=slot.querySelectorAll('ellipse')
 const g=canvas.getContext('2d')
 let w,h,start=0,last=0,clock=0,jump=0,next=11500,frame=0,dead=false
 const surface=x=>76+1.3*Math.sin(x/12)
 function drawFish(t){
   const still=t>1610||reduced.matches,u=Math.max(0,Math.min(1,(t-260)/930)),x=43+134*u
   const height=surface(x)-226*u*(1-u),tilt=Math.atan2(226*(2*u-1),134)*180/Math.PI
   const stretch=1-.17*Math.sin(Math.PI*Math.min(1,t/260))
   fish.setAttribute('transform',still?'translate(110 52) scale(1.12) rotate(-12)':'translate('+x+' '+(t<260?54+19*t/260:t>1190?height+Math.min(27,(t-1190)*.16):height)+') rotate('+(t<260?-12-47*t/260:tilt)+') scale('+stretch+' 1)')
   fish.style.opacity=still?1:t>1190?0:1
   if(!still&&t>1350){fish.setAttribute('transform','translate(110 52) scale(1.12) rotate(-12)');fish.style.opacity=(t-1350)/260}
   tail.setAttribute('transform','rotate('+(still?0:16*Math.sin(t/56))+' 43 21)')
   rings.forEach((r,i)=>{
     let v=(t-1190-i*86)/330
     r.setAttribute('cx',177);r.setAttribute('cy',76);r.setAttribute('rx',Math.max(0,3+31*v));r.setAttribute('ry',Math.max(0,1+5*v))
     r.style.opacity=!still&&v>0&&v<1?.85*(1-v):0
   })
 }
 function waves(){
   g.clearRect(0,0,w,h)
   for(let j=0;j<3;j++)for(let i=0;i<7;i++){
     const phase=clock*2*Math.PI/[36000,44000,29000][j]+j*2.1
     g.beginPath()
     for(let x=0;x<=w+6;x+=6){
       const a=x/w,y=.86+.012*i+.065*Math.sin(5*a+phase+.06*i)+.045*Math.cos(8*a-phase+.10*i)
       g.lineTo(x,h*y)
     }
     g.strokeStyle='rgba(16,131,114,'+(.052+j*.014)+')';g.stroke()
   }
 }
 function resize(){
   w=canvas.clientWidth;h=canvas.clientHeight
   const d=Math.min(devicePixelRatio,2)
   canvas.width=w*d;canvas.height=h*d;g.setTransform(d,0,0,d,0,0)
   if(w&&h)waves()
 }
 const title=slot.parentElement.querySelector('.identityCycle')
 let leaps=0
 function leap(){
   jump=clock
   const quote=++leaps%3===2
   title.classList.toggle('showQuote',quote)
   next=clock+(quote?8000:10500+2000*Math.random())
 }
 function tick(now){
   if(dead||document.hidden||!canvas.isConnected)return
   clock+=start?Math.min(100,now-start):0;start=now
   if(clock>=next)leap()
   if(clock-jump<1750)drawFish(clock-jump)
   if(now-last>65){waves();last=now}
   frame=requestAnimationFrame(tick)
 }
 function reset(){
   cancelAnimationFrame(frame);start=0;drawFish(1800)
   if(reduced.matches){title.classList.remove('showQuote');leaps=0}
   if(!document.hidden&&!reduced.matches)frame=requestAnimationFrame(tick)
 }
 slot.onpointerenter=()=>{if(!reduced.matches&&clock-jump>2300)leap()}
 const ro=new ResizeObserver(resize);ro.observe(canvas)
 document.addEventListener('visibilitychange',reset);reduced.addEventListener('change',reset);reset()
 return ()=>{dead=true;cancelAnimationFrame(frame);ro.disconnect();document.removeEventListener('visibilitychange',reset);reduced.removeEventListener('change',reset)}
}
