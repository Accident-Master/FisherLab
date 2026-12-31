import {direction,label as stanceLabel} from './stance.js'
const reduced=matchMedia('(prefers-reduced-motion: reduce)')
function surface(c){
 let d=Math.min(devicePixelRatio,2),w=c.clientWidth,h=c.clientHeight;c.width=w*d;c.height=h*d
 let ctx=c.getContext("2d");ctx.scale(d,d);return [ctx,w,h]
}
export function map(root,select,status,labels,key){
 let c=root.querySelector('canvas'),tip=root.querySelector('.tip'),view=root.querySelector('[name=view]'),filter=root.querySelector('[name=filter]')
 let g,w,h,W,picked='',group='',hover='',pts=[],links=[],pan={x:0,y:0,z:1},saved=null,drag,anim=0,started=0,focusMotion=null,neighbors=new Set(),old=new Map()
 let coords=new Map(),from=new Map(),lastRound=-1
 const palette=['#177d78','#b06945','#5469a0','#a58535','#617b52','#925678','#48839a','#846456']
 const storage="viewport332/"+key
 try{let o=JSON.parse(sessionStorage.getItem(storage));if(o){pan=o.pan;filter.value=o.filter;view.value=o.view;group=o.group}}catch{}
 const remember=()=>sessionStorage.setItem(storage,JSON.stringify({view:view.value,...(picked&&saved?saved:{group,pan,filter:filter.value})}))
 const colors=['#b6c7c9','#5394b8','#d49a45','#098270','#b76250'],opinion=['#b6c7c9','#be7258','#8095aa','#098270']
 let ease=1
 const xy=p=>{let a=from.get(p.id)||p;return [w/2+pan.x+(a.x+(p.x-a.x)*ease-w/2)*pan.z,h/2+pan.y+(a.y+(p.y-a.y)*ease-h/2)*pan.z]}
 const fadeTo=end=>{focusMotion={start:performance.now(),from:{...pan},end};draw()}
 function layout(){
 if(!W||!w)return
 let mode=view.value,groups=[...new Set(W.nodes.map(p=>p.group))].sort(),agg=W.nodes.length>150&&!group,flat=group||groups.length===1
 let relevant=p=>!filter.value||(filter.value==='silent'?p.aware&&!p.spoken:status(p)==filter.value)
 let ptsById={},data=new Map(W.nodes.map(p=>[p.id,p]))
 pts=[];neighbors=new Set(W.ties[picked]||[])
 if(picked)for(let [id,l] of Object.entries(W.ties))if(l.includes(picked))neighbors.add(id)
 let sw=w-64,sh=h-156,vert=w<550,cy=h/2+9
 const source={x:w/2,y:cy,id:'institution',name:'发布方',radius:16,source:true}
 if(['latest','all'].includes(mode))pts.push(source)
 ptsById.institution=source
 groups.forEach((id,i)=>{
 let members=W.nodes.filter(p=>p.group===id),a=i*6.283/groups.length-(vert?Math.PI/2:Math.PI/6)
 let cx=w/2+(flat?0:sw*(agg?.355:.287)*Math.cos(a)),y=cy+(flat?0:sh*(agg?.35:.275)*Math.sin(a))
 if(!agg&&group&&group!==id)return
 if(agg){
 let n=members.filter(relevant).length
 if(!n)return
 let p={id,x:cx,y,name:'社区 '+(i+1),cluster:true,count:n,aware:members.filter(p=>relevant(p)&&p.aware).length,done:members.filter(p=>relevant(p)&&status(p)===3).length,radius:Math.min(39,sw/10,sh/10)}
 pts.push(p);ptsById[id]=p
 }else{
 let r=flat?.45:.215,rx=sw*r,ry=sh*r,rad=Math.max(3,Math.min(13,Math.sqrt(rx*ry/members.length)*.435))
 members.forEach((p,k)=>{
 if(!relevant(p))return
 let angle=k*2.39996+i*4,dist=Math.sqrt((k+.45)/members.length)
 let node={...p,x:cx+Math.cos(angle)*dist*rx,y:y+Math.sin(angle)*dist*ry,radius:rad}
 ptsById[p.id]=node;pts.push(node)
 })
 }
 })
 if(W.social&&!agg){
   let weights=new Map()
   for(let [a,b,f,t] of W.social.edges){
     let u=ptsById[a],v=ptsById[b];if(!u||!v)continue
     let m=weights.get(a)||[0,0,0],q=((f+t)/20000)**3*(u.group===v.group?1:.2)
     m[0]+=(v.x-u.x)*q;m[1]+=(v.y-u.y)*q;m[2]+=q;weights.set(a,m)
   }
   for(let p of pts)if(!p.source){
     let m=weights.get(p.id),v=W.social.rank[p.id]
     if(m){p.x+=m[0]*.42/(1+m[2]);p.y+=m[1]*.42/(1+m[2])}
     p.radius*=.79+Math.min(.64,(mode==='position'?v.prior/12000:Math.sqrt(v.impact/9000)))
   }
 }
 coords=new Map(pts.map(p=>[p.id,{x:p.x,y:p.y}]))
 let pairs=new Map()
 function link(a,b,t,e,n=1){
 if(agg){a=data.get(a)?.group||a;b=data.get(b)?.group||b}
 let s=ptsById[a],d=ptsById[b];if(!s||!d||a===b)return
 let k=a+'-'+b,l=pairs.get(k);if(l){l.count+=n;if(t>=l.t){l.t=t;l.e=e}return}
 pairs.set(k,{s,d,count:n,t,e})
 }
 if(W.social){
   if(['latest','all'].includes(mode))for(let a of W.social.delivered||[])link(a.sender,a.target,W.r,a.id)
   if(['trust','familiar','circle'].includes(mode))for(let [a,b,f,t] of W.social.edges)if(mode!=='circle'||data.get(a)?.group!==data.get(b)?.group)link(a,b,null,null,1+Math.round((mode==='trust'?t:f)/1100))
 }
 if(mode==='ties')for(let [a,list] of Object.entries(W.ties))for(let b of list)link(a,b)
 if(mode==='latest'||mode==='all')for(let [a,b,t,e,n,last] of W.edges)if(t===W.r||mode==='all')link(a,b,t,e,mode==='all'?n:last)
 links=[...pairs.values()].sort((a,b)=>Number(b.s.id===picked||b.d.id===picked)-Number(a.s.id===picked||a.d.id===picked)||(b.t-a.t))
 let count=links.length;links=links.slice(0,300)
 let l=mode==='att'?['未收到','反对','中立','支持']:labels
 root.querySelector('.legend').innerHTML=(agg?'点击社区查看居民 · '+W.nodes.length+' 人':l.map((name,i)=>'<span><i style="background:'+(mode==='att'?opinion:colors)[i]+';border-radius:'+([2,4].includes(i)?'2px':'50%')+'"></i>'+name+'</span>').join(''))+(count>300?' 300 / '+count+' 条边':'')
 if(W.social){
   let legend=root.querySelector('.legend')
   if(mode==='circle'&&!agg)legend.innerHTML=groups.map((k,j)=>'<span><i style="background:'+palette[j]+'"></i>社区 '+(j+1)+'</span>').join('')
   legend.insertAdjacentHTML('beforeend','<small>'+(agg?' · 圆环为阅知比例':(mode==='position'?'大小为初始地位':'大小为动态影响')+' · 金环标跨圈触达')+({trust:' · 粗线高信任',familiar:' · 粗线更熟悉',latest:' · 箭头为实际送达',circle:' · 仅跨圈边',service:' · 行动状态'}[mode]||'')+'</small>')
 }
 draw()
 }
 let pulse=new Set(),rays=[]
 function draw(now=performance.now()){
 cancelAnimationFrame(anim)
 if(!W)return
 let elapsed=reduced.matches?2000:now-started,k=Math.min(1,elapsed/450)
 ease=1-(1-Math.max(0,k))**3
 if(focusMotion){
 let f=focusMotion,q=reduced.matches?1:Math.min(1,Math.max(0,(now-f.start)/420))
 for(let key in pan)pan[key]=f.from[key]+(f.end[key]-f.from[key])*(1-(1-q)**3)
 if(q===1)focusMotion=null
 }
 g.clearRect(0,0,w,h);g.textAlign='center';g.textBaseline='middle'
 function dot(x,y,r,color){g.fillStyle=color;g.beginPath();g.arc(x,y,Math.max(0,r),0,7);g.fill()}
 for(let {s,d,count,t} of links){
 let [x,y]=xy(s),[u,v]=xy(d),hot=picked&&(s.id===picked||d.id===picked),rel=['ties','circle','familiar'].includes(view.value)
 let ang=Math.atan2(v-y,u-x),dx=Math.cos(ang),dy=Math.sin(ang),end=d.radius*Math.sqrt(pan.z)+4
 g.globalAlpha=picked&&!hot?.075:hot?.92:rel?.25:.53
 g.lineWidth=hot?2:Math.min(5,.75+Math.log(count)*.9)
 g.strokeStyle=hot?'#08796c':rel?'#9bafab':'#69a99f'
 g.beginPath();g.moveTo(x,y);g.lineTo(u-dx*end,v-dy*end);g.stroke()
 if(!rel){
 let a=u-dx*end,b=v-dy*end
 g.beginPath();g.moveTo(a,b);g.lineTo(a-6*dx+3*dy,b-6*dy-3*dx);g.lineTo(a-6*dx-3*dy,b-6*dy+3*dx);g.fillStyle=g.strokeStyle;g.fill()
 let f=(elapsed-((x+y)%210))/880
 if(t===W.r&&f>=0&&f<1)dot(x+f*(a-x),y+f*(b-y),3,'#008371')
 }}
 if(rays.length&&view.value==='latest'){
 const idx=new Map(pts.map(p=>[p.id,p]))
 g.globalAlpha=.55;g.strokeStyle='#238b7b';g.setLineDash([4,4])
 for(let [a,b] of rays.slice(0,250)){
 if(!idx.has(a)||!idx.has(b))continue
 g.beginPath();g.moveTo(...xy(idx.get(a)));g.lineTo(...xy(idx.get(b)));g.stroke()
 }
 g.setLineDash([]);g.globalAlpha=1
 }
 for(let p of pts){
 let [x,y]=xy(p),sel=p.id===picked||p.id===hover,r=p.radius*Math.sqrt(pan.z)*(sel?1.18:1)
 if(x<-90||y<-90||x>w+90||y>h+90)continue
 g.globalAlpha=picked&&!sel&&!neighbors.has(p.id)&&!p.source?.22:1
 if(pulse.has(p.id))dot(x,y,r+(p.cluster?10:5),"#90decc")
 if(p.source){dot(x,y,17,'#234942');g.fillStyle='white';g.font='14px Microsoft YaHei';g.fillText('发',x,y);continue}
 if(p.cluster){
 dot(x,y,r+6,'#dbece6');dot(x,y,r,'white');g.lineWidth=4;g.strokeStyle='#0b8776';g.beginPath();g.arc(x,y,r+1,-Math.PI/2,-Math.PI/2+6.283*p.aware/p.count);g.stroke()
 g.fillStyle='#25453f';g.font='600 16px Segoe UI';g.fillText(p.count,x,y);g.font='13px Microsoft YaHei';g.fillText(p.name,x,y+r+18);continue
 }
 let a=status(p),col=view.value==='circle'?palette[+p.group.slice(1)%8]:view.value==='att'?opinion[!p.aware?0:direction(p.att)+2]:colors[a]
 if(!old.size)r*=.55+.45*k
 if(W.social?.rank[p.id]?.bridge)dot(x,y,r+3,'#d7a34c')
 if(sel){dot(x,y,r+6,'#8ac7ba');dot(x,y,r+4,'white')}
 g.fillStyle=col;g.strokeStyle='white';g.lineWidth=2;g.beginPath()
 if([2,4].includes(a)&&view.value!=='att')g.roundRect(x-r,y-r,2*r,2*r,4)
 else g.arc(x,y,r,0,7)
 g.fill();g.stroke()
 if(old.has(p.id)&&old.get(p.id)!==a&&elapsed<420&&view.value!=='att'){g.globalAlpha*=1-k;dot(x,y,r-1,colors[old.get(p.id)]);g.globalAlpha=1}
 if(r>8){g.fillStyle='white';g.font='600 '+Math.round(Math.min(16,r))+'px Microsoft YaHei';g.fillText(view.value==='att'?p.aware?['−','·','+'][direction(p.att)+1]:'':a===3?'✓':a===4?'!':p.name[0],x,y)}
 if(sel||pan.z>2.1&&r>=11){g.font='12px Microsoft YaHei';g.fillStyle='#204940';g.fillText(p.name,x,y+r+12)}
 }
 g.globalAlpha=1;if(elapsed<1160||focusMotion)anim=requestAnimationFrame(draw)
 }
 function hit(x,y){return pts.find(p=>{let [a,b]=xy(p);return Math.hypot(a-x,b-y)<Math.max(9,p.radius*Math.sqrt(pan.z)+2)})}
 c.onpointerdown=e=>{drag={x:e.offsetX,y:e.offsetY,pan:{...pan}};c.setPointerCapture(e.pointerId);tip.hidden=true}
 c.onpointermove=e=>{
 let x=e.offsetX,y=e.offsetY
 if(drag){pan.x=drag.pan.x+x-drag.x;pan.y=drag.pan.y+y-drag.y;draw();return}
 let p=hit(x,y);hover=p?.id;c.style.cursor=p?'pointer':'grab'
 let text=p?p.cluster?p.name+' · 已知晓 '+p.aware+' · 已行动 '+p.done:p.source?'发布方':p.name+' · '+p.id+' · '+p.role+' · '+labels[status(p)]+(p.k_out!=null?' · 出度'+p.k_out+'/入度'+p.k_in:''):''
 if(!p)for(let l of links){let [a,b]=xy(l.s),[u,v]=xy(l.d),f=((x-a)*(u-a)+(y-b)*(v-b))/((u-a)**2+(v-b)**2)
 if(f>0&&f<1&&Math.hypot(x-a-f*(u-a),y-b-f*(v-b))<3){text=l.s.name+' → '+l.d.name+(l.t?' · 第 '+l.t+' 轮 · '+l.e:' · 社会关系')+' × '+l.count;break}}
 tip.textContent=text;tip.hidden=!text;tip.style.left=Math.max(5,Math.min(w-248,x+16))+'px';tip.style.top=Math.min(h-85,y+10)+'px';draw()
 }
 c.onpointerleave=()=>{tip.hidden=true;hover='';draw()}
 c.onpointercancel=()=>drag=null
 c.onpointerup=e=>{let d=drag;drag=null;if(!d||Math.hypot(e.offsetX-d.x,e.offsetY-d.y)>5)return
 let p=hit(e.offsetX,e.offsetY);if(p?.cluster){group=p.id;pan={x:0,y:0,z:1};layout()}else if(p&&!p.source)select(p.id)}
 function zoom(step,x=w/2,y=h/2){let z=Math.min(5,Math.max(.5,pan.z*Math.pow(1.25,step))),s=z/pan.z;pan={z,x:(x-w/2)*(1-s)+pan.x*s,y:(y-h/2)*(1-s)+pan.y*s};remember();draw()}
 c.onwheel=e=>{e.preventDefault();zoom(-Math.sign(e.deltaY),e.offsetX,e.offsetY)}
 view.onchange=filter.onchange=()=>{layout();remember()}
 let ro=new ResizeObserver(()=>{[g,w,h]=surface(c);layout()});ro.observe(c)
 return {preview(edges,items){
   pulse=new Set(items.keys());rays=edges
   if(pts.some(p=>p.cluster)){
     const ids=new Map(W.nodes.map(p=>[p.id,p.group]))
     pulse=new Set([...pulse].map(x=>ids.get(x)))
     const links=new Map()
     for(const [a,b] of edges){
       const src=ids.get(a)||a,dst=ids.get(b)||b
       if(src!==dst)links.set(src+'/'+dst,[src,dst])
     }
     rays=[...links.values()]
   }
   draw()
 },set(data){pulse.clear();rays=[];old=new Map(W?.nodes.map(p=>[p.id,status(p)])||[]);from=W&&data.social&&data.r===lastRound+1?coords:new Map();W=data;if(!data.social||lastRound!==data.r)started=performance.now();lastRound=data.r;layout()},zoom,reset(){group='';filter.value='';layout();fadeTo({x:0,y:0,z:1})},focus(id){
 if(id&&!picked)saved={group,filter:filter.value,pan:{...pan}}
 picked=id
 if(!id){if(saved){group=saved.group;filter.value=saved.filter;fadeTo(saved.pan)}layout();return}
 filter.value='';if(W.nodes.length>150)group=W.nodes.find(x=>x.id===id).group;layout()
 let p=pts.find(x=>x.id===id);if(p){let z=1.5;fadeTo({x:(w/2-p.x)*z,y:(h/2-p.y)*z,z})}
 },destroy(){remember();cancelAnimationFrame(anim);ro.disconnect()}}
}
