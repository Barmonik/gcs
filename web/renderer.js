'use strict';
// Только визуальные эффекты: координаты, попадания и счёт задаёт сервер.
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
const history = [], particles = [], flashes = [], rings = [], notices = [];
let scenery = null, sceneryKey = '', lastFrame = 0, shake = 0, damageTint = 0;
let hitMarker = 0, renderedPlayers = [], latestVisual = null;
const shotTimes = new Map();
let seed = 731;
function random() { seed = (1664525 * seed + 1013904223) >>> 0; return seed / 4294967296; }
function resetVisuals() {
 history.length = particles.length = flashes.length = rings.length = notices.length = 0;
 latestVisual = null; renderedPlayers = []; shotTimes.clear(); shake = damageTint = hitMarker = 0;
}
function burst(x, y, color, count, speed = 90) {
 if (reducedMotion.matches) return;
 for (let i = 0; i < count && particles.length < 220; i++) {
  const a = Math.random() * Math.PI * 2, v = speed * (.3 + Math.random());
  particles.push({x, y, vx: Math.cos(a)*v, vy: Math.sin(a)*v, life: .25 + Math.random()*.35, color});
 }
}
function acceptState(next) {
 if(latestVisual?.match?.id !== next.match?.id) resetVisuals();
 if (latestVisual && next.tick === latestVisual.tick) return;
 const now = performance.now(), before = latestVisual;
 if (before) {
  for (const p of next.players) {
   const old = before.players.find(q => q.id === p.id);
   if (!old) continue;
   if (p.hp < old.hp) {
    burst(p.x, world.height-p.y, '#ffd08b', 14);
    if (p.id === world.id) { damageTint = .36; shake = 5; }
    else if (before.bullets.some(b=>b.owner===world.id && Math.hypot(b.x-p.x,b.y-p.y)<90)) hitMarker = .16;
   }
   if (p.hp === 0 && old.hp > 0) {
    rings.push({x:p.x, y:world.height-p.y, life:.6, spawn:false});
    notices.unshift({text:'P'+p.id+' · ВЫБЫЛ', until:now+3000});
    notices.splice(4);
   }
   if (old.hp === 0 && p.hp > 0) rings.push({x:p.x,y:world.height-p.y,life:.7,spawn:true});
  }
 }
 for (const b of next.bullets) {
  const owner = next.players.find(p => p.id === b.owner);
  if (!owner) continue;
  // Вспышка привязана к появившейся рядом с оружием серверной пуле.
  if (Math.hypot(b.x-owner.x,b.y-owner.y) < 95 && now-(shotTimes.get(b.owner)||-1000)>(owner.weapon==='rifle'?85:230)) {
   shotTimes.set(b.owner,now);
   const a=owner.angle*Math.PI/180;
   const x=owner.x+Math.cos(a)*29,y=world.height-owner.y-Math.sin(a)*29;
   flashes.push({x,y,a,life:.085});
   burst(x,y,'#ffce83',4,55);
   if (b.owner===world.id) shake=Math.max(shake,1.8);
  }
 }
 latestVisual=next;
 history.push({time:now,state:next});
 while(history.length>12) history.shift();
}
// Интерполяция между полученными снимками, без предсказания коллизий на клиенте.
function smoothPlayers(now) {
 if (!history.length) return [];
 const target=now-85;
 while(history.length>2 && history[1].time<target) history.shift();
 const a=history[0], b=history[1]||a;
 const t=a===b?1:Math.max(0,Math.min(1,(target-a.time)/(b.time-a.time||1)));
 return b.state.players.map(p=>{
  const old=a.state.players.find(q=>q.id===p.id);
  if(!old||old.hp<=0||p.hp<=0||Math.hypot(old.x-p.x,old.y-p.y)>100)return {...p};
  const da=((p.angle-old.angle+540)%360)-180;
  return {...p,x:old.x+(p.x-old.x)*t,y:old.y+(p.y-old.y)*t,angle:old.angle+da*t};
 });
}
function buildScenery() {
 const c=document.createElement('canvas');c.width=world.width;c.height=world.height;
 const g=c.getContext('2d'),w=c.width,h=c.height;seed=731;
 g.fillStyle='#222c31';g.fillRect(0,0,w,h);
 // Бетонные плиты и процедурное зерно создаются один раз, не в каждом кадре.
 for(let y=0;y<h;y+=50)for(let x=0;x<w;x+=50){
  const v=37+Math.floor(random()*9);g.fillStyle=`rgb(${v},${v+9},${v+13})`;g.fillRect(x+1,y+1,48,48);
  g.fillStyle='rgba(255,255,255,.025)';g.fillRect(x+2,y+2,46,1);
 }
 for(let i=0;i<13000;i++){g.fillStyle=random()>.5?'rgba(255,255,255,.035)':'rgba(0,0,0,.12)';g.fillRect(random()*w,random()*h,1+random()*2,1);}
 // Разметка служебного проезда и вентиляционные решётки — декор без коллизий.
 g.strokeStyle='#a18b4b';g.lineWidth=2;g.setLineDash([18,14]);
 g.strokeRect(28,28,w-56,h-56);g.setLineDash([]);
 g.fillStyle='#91a4ac';g.globalAlpha=.22;g.font='bold 55px monospace';g.fillText('SECTOR / 01',44,108);
 g.font='12px monospace';g.fillText('CONTOUR   //   FREE-FOR-ALL',w-315,h-44);g.globalAlpha=1;
 for(const [x,y] of [[65,180],[880,485],[580,560]]){
  g.fillStyle='#172025';g.fillRect(x,y,48,26);g.strokeStyle='#45535a';g.lineWidth=2;
  for(let k=4;k<46;k+=6){g.beginPath();g.moveTo(x+k,y+3);g.lineTo(x+k,y+23);g.stroke();}
 }
 for(let i=0;i<35;i++){
  const x=random()*w,y=random()*h;g.strokeStyle='rgba(12,18,21,.4)';g.lineWidth=1;
  g.beginPath();g.moveTo(x,y);g.lineTo(x+12,y+4);g.lineTo(x+20,y-3);g.stroke();
 }
 for(const [i,[x,y,ww,hh]] of world.walls.entries()){
  const sy=h-y-hh;
  g.fillStyle='rgba(0,0,0,.32)';g.fillRect(x+9,sy+12,ww,hh);
  g.fillStyle='#151d21';g.fillRect(x-3,sy-3,ww+6,hh+6);
  g.fillStyle=i%2?'#57615b':'#505f65';g.fillRect(x,sy,ww,hh);
  g.fillStyle='rgba(255,255,255,.14)';g.fillRect(x+2,sy+2,ww-4,4);
  g.fillStyle='rgba(0,0,0,.3)';g.fillRect(x+2,sy+hh-7,ww-4,7);
  g.save();g.beginPath();g.rect(x+5,sy+7,ww-10,hh-14);g.clip();
  g.strokeStyle='rgba(13,23,26,.45)';g.lineWidth=3;
  for(let k=-hh;k<ww+hh;k+=32){g.beginPath();g.moveTo(x+k,sy);g.lineTo(x+k+hh,sy+hh);g.stroke();}
  g.restore();
  g.fillStyle='#263338';g.fillRect(x+10,sy+hh/2-10,Math.min(ww-20,90),20);
  g.fillStyle='#d8ddcf';g.font='bold 10px monospace';g.textAlign='left';g.fillText('C-'+String(i+1).padStart(2,'0'),x+16,sy+hh/2+4);
  for(const xx of [x+7,x+ww-7])for(const yy of [sy+8,sy+hh-9]){g.fillStyle='#202d32';g.beginPath();g.arc(xx,yy,2,0,Math.PI*2);g.fill();}
  g.save();g.beginPath();g.rect(x,sy+hh-5,ww,5);g.clip();g.fillStyle='#cfad58';
  for(let k=0;k<ww;k+=16)g.fillRect(x+k,sy+hh-5,8,5);g.restore();
 }
 const vignette=g.createRadialGradient(w/2,h/2,180,w/2,h/2,650);
 vignette.addColorStop(0,'transparent');vignette.addColorStop(1,'rgba(0,0,0,.48)');g.fillStyle=vignette;g.fillRect(0,0,w,h);
 return c;
}
// Совместимость с браузерами без CanvasRenderingContext2D.roundRect.
function roundedBody(x,y,w,h,r) {
 ctx.beginPath();
 if(typeof ctx.roundRect==='function'){ctx.roundRect(x,y,w,h,r);return;}
 ctx.moveTo(x+r,y);ctx.arcTo(x+w,y,x+w,y+h,r);
 ctx.arcTo(x+w,y+h,x,y+h,r);ctx.arcTo(x,y+h,x,y,r);
 ctx.arcTo(x,y,x+w,y,r);ctx.closePath();
}
function soldier(p,now) {
 const x=p.x,y=world.height-p.y,me=p.id===world.id,alive=p.hp>0;
 if(!alive){
  ctx.strokeStyle='#8d999d';ctx.lineWidth=2;ctx.beginPath();ctx.arc(x,y,16,0,Math.PI*2);ctx.stroke();
  ctx.font='11px monospace';ctx.textAlign='center';ctx.fillStyle='#e3e7e7';ctx.fillText(p.respawn.toFixed(1)+' с',x,y-25);return;
 }
 const a=(me?Math.atan2(mouse.y-p.y,mouse.x-p.x):p.angle*Math.PI/180);
 const shotAge=now-(shotTimes.get(p.id)||-1000), recoil=shotAge<110?(1-shotAge/110)*4:0;
 const prior=history[0]?.state.players.find(q=>q.id===p.id);
 const moving=prior&&Math.hypot(prior.x-p.x,prior.y-p.y)>.3;
 const step=moving&&!reducedMotion.matches?Math.sin(now*.022+p.id)*3:0;
 ctx.save();ctx.translate(x,y);
 if(me){ctx.strokeStyle='#81d8ee';ctx.lineWidth=1;ctx.beginPath();ctx.arc(0,0,21,0,Math.PI*2);ctx.stroke();}
 ctx.fillStyle='rgba(0,0,0,.4)';ctx.beginPath();ctx.ellipse(3,5,17,12,0,0,Math.PI*2);ctx.fill();
 ctx.rotate(-a);
 ctx.fillStyle='#101a20';ctx.fillRect(-9+step,-12,13,8);ctx.fillRect(-9-step,4,13,8);
 ctx.fillStyle=me?'#509eb1':'#bca27a';ctx.strokeStyle='#132126';ctx.lineWidth=2;
 roundedBody(-12,-12,25,24,8);ctx.fill();ctx.stroke();
 ctx.fillStyle=me?'#244e5c':'#665b48';ctx.fillRect(-9,-9,11,18);
 ctx.fillStyle='#d0c4a1';ctx.beginPath();ctx.arc(11,-9,4,0,Math.PI*2);ctx.arc(13,8,4,0,Math.PI*2);ctx.fill();
 ctx.fillStyle='#10191e';ctx.fillRect(9-recoil,-4,23,8);ctx.fillStyle='#879b9e';ctx.fillRect(15-recoil,-3,12,2);
 ctx.fillStyle=me?'#91bec9':'#d5c3a0';ctx.beginPath();ctx.arc(-1,0,9,0,Math.PI*2);ctx.fill();ctx.stroke();
 ctx.fillStyle='#25363b';ctx.fillRect(2,-6,5,12);ctx.restore();
 ctx.textAlign='center';ctx.font='bold 11px monospace';ctx.fillStyle='#f1f3ef';
 ctx.fillText((p.bot?'БОТ / ':'')+'P'+p.id+(me?' / ВЫ':''),x,y-31);
 // Здоровье читается и по длине, и по числу в таблице; цвет не несёт уникальный смысл.
 ctx.fillStyle='#101a20';ctx.fillRect(x-18,y+25,36,4);ctx.fillStyle=me?'#81d8ee':'#d1b685';ctx.fillRect(x-18,y+25,36*p.hp/100,4);
}
function draw(now=performance.now()) {
 updateCombatHud(now);
 const dt=Math.min((now-lastFrame)/1000||0,.05);lastFrame=now;
 const key=JSON.stringify([world.width,world.height,world.walls]);
 if(key!==sceneryKey){scenery=buildScenery();sceneryKey=key;}
 ctx.save();ctx.clearRect(0,0,canvas.width,canvas.height);
 if(!reducedMotion.matches&&shake>.1)ctx.translate(Math.sin(now*.1)*shake,Math.cos(now*.13)*shake*.6);
 ctx.drawImage(scenery,0,0);
 renderedPlayers=smoothPlayers(now);
 for(const p of renderedPlayers)soldier(p,now);
 if(state)for(const b of state.bullets){
  const owner=state.players.find(p=>p.id===b.owner);
  const old=history.length>1?history[history.length-2].state.bullets.filter(q=>q.owner===b.owner).sort((a,c)=>Math.hypot(a.x-b.x,a.y-b.y)-Math.hypot(c.x-b.x,c.y-b.y))[0]:null;
  let a=owner?owner.angle*Math.PI/180:0;
  if(old&&Math.hypot(b.x-old.x,b.y-old.y)>1&&Math.hypot(b.x-old.x,b.y-old.y)<85)a=Math.atan2(b.y-old.y,b.x-old.x);
  const x=b.x,y=world.height-b.y;
  ctx.strokeStyle='#ffc66d';ctx.lineWidth=2;ctx.beginPath();ctx.moveTo(x-Math.cos(a)*19,y+Math.sin(a)*19);ctx.lineTo(x,y);ctx.stroke();
  ctx.fillStyle='#fff3cd';ctx.beginPath();ctx.arc(x,y,2.5,0,Math.PI*2);ctx.fill();
 }
 for(let i=flashes.length-1;i>=0;i--){const f=flashes[i];f.life-=dt;if(f.life<=0){flashes.splice(i,1);continue;}
  ctx.save();ctx.translate(f.x,f.y);ctx.rotate(-f.a);ctx.fillStyle='#fff0b9';ctx.beginPath();ctx.moveTo(-3,-5);ctx.lineTo(19,0);ctx.lineTo(-3,5);ctx.fill();ctx.restore();
 }
 for(let i=particles.length-1;i>=0;i--){const p=particles[i];p.life-=dt;if(p.life<=0){particles.splice(i,1);continue;}p.x+=p.vx*dt;p.y+=p.vy*dt;p.vx*=Math.exp(-4*dt);p.vy*=Math.exp(-4*dt);ctx.globalAlpha=Math.min(1,p.life*4);ctx.fillStyle=p.color;ctx.fillRect(p.x,p.y,2,2);}ctx.globalAlpha=1;
 for(let i=rings.length-1;i>=0;i--){const r=rings[i];r.life-=dt;if(r.life<=0){rings.splice(i,1);continue;}ctx.globalAlpha=r.life;ctx.strokeStyle=r.spawn?'#81d8ee':'#edc18c';ctx.lineWidth=2;ctx.beginPath();ctx.arc(r.x,r.y,18+(1-r.life)*38,0,Math.PI*2);ctx.stroke();}ctx.globalAlpha=1;
 ctx.restore();
 if(damageTint>0){ctx.fillStyle=`rgba(211,93,68,${damageTint*.4})`;ctx.fillRect(0,0,canvas.width,canvas.height);}
 damageTint=Math.max(0,damageTint-dt);shake*=Math.exp(-18*dt);hitMarker=Math.max(0,hitMarker-dt);
 if(token){
  const x=mouse.x,y=world.height-mouse.y;
  ctx.strokeStyle=hitMarker?'#ffd78c':'#dfefef';ctx.lineWidth=1.5;ctx.beginPath();
  for(const [dx,dy] of [[1,0],[-1,0],[0,1],[0,-1]]){ctx.moveTo(x+dx*5,y+dy*5);ctx.lineTo(x+dx*12,y+dy*12);}ctx.stroke();
  if(hitMarker){ctx.beginPath();for(const [dx,dy] of [[1,1],[-1,1],[1,-1],[-1,-1]]){ctx.moveTo(x+dx*6,y+dy*6);ctx.lineTo(x+dx*11,y+dy*11);}ctx.stroke();}
 }
 ctx.textAlign='right';ctx.font='11px monospace';
 notices.filter(n=>n.until>now).forEach((n,i)=>{ctx.fillStyle='rgba(12,20,24,.85)';ctx.fillRect(world.width-190,18+i*30,172,24);ctx.fillStyle='#e5e8de';ctx.fillText(n.text,world.width-29,34+i*30);});
 if(token && state?.match?.finished){
  ctx.fillStyle='rgba(10,18,23,.82)';ctx.fillRect(0,world.height/2-85,world.width,170);
  ctx.textAlign='center';ctx.fillStyle='#f0f1e9';ctx.font='bold 34px system-ui';
  ctx.fillText('P'+state.match.winner+' — ПОБЕДИТЕЛЬ',world.width/2,world.height/2-15);
  ctx.fillStyle='#b4c5cb';ctx.font='16px system-ui';ctx.fillText('10 ФРАГОВ / МАТЧ ЗАВЕРШЁН',world.width/2,world.height/2+20);
  ctx.fillText('Откройте «Меню» → «Реванш», чтобы сыграть снова',world.width/2,world.height/2+50);
 }
 if(!token){
  ctx.fillStyle='rgba(11,19,24,.66)';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.textAlign='center';ctx.fillStyle='#8bd4e4';ctx.font='12px monospace';ctx.fillText('СЕКТОР 01 / СВОБОДНЫЙ БОЙ',world.width/2,world.height/2-45);
  ctx.fillStyle='#f0f1e9';ctx.font='bold 38px system-ui';ctx.fillText('ЗАЙМИ СВОЮ ПОЗИЦИЮ',world.width/2,world.height/2);
  ctx.font='15px system-ui';ctx.fillStyle='#b4c5cb';ctx.fillText('Войти в игру ↓   /   Вторая вкладка — второй игрок',world.width/2,world.height/2+35);
 }
 requestAnimationFrame(draw);
}
draw();
