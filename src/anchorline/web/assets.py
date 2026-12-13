"""Dashboard styling and behaviour, inlined into every page (one request, nothing to deploy separately).

Design: dark-first, a lime -> teal -> blue accent, Space Grotesk text with IBM Plex Mono labels, a quiet
star-field, cards that lift and glow under the cursor, scroll reveals, a light/dark switch and a guided tour.
Everything is progressive: with JavaScript off, or with "reduce motion" on, every page is fully readable
and static. No external scripts; only Google Fonts (with system-font fallbacks).
"""

THEME_BOOT = """(function(){var d=document.documentElement;d.classList.add('js');
try{var t=localStorage.getItem('al-theme');if(t!=='light'&&t!=='dark'){t=matchMedia('(prefers-color-scheme: light)').matches?'light':'dark'}d.dataset.theme=t}catch(e){d.dataset.theme='dark'}
try{if(matchMedia('(prefers-reduced-motion: reduce)').matches)d.classList.add('rm')}catch(e){}})();"""

CSS = r"""
:root{--r:18px;--ease:cubic-bezier(.22,1,.36,1);
--sans:"Space Grotesk",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--mono:"IBM Plex Mono",ui-monospace,SFMono-Regular,Consolas,monospace}
html[data-theme=dark]{color-scheme:dark;--bg:#05090d;--bg2:#09121a;--ink:#e9f1f5;--dim:#97a9b4;--line:rgba(148,167,179,.17);
--card:linear-gradient(160deg,rgba(11,20,28,.82),rgba(6,10,14,.55));--head:rgba(5,9,13,.72);
--lime:#9ac431;--teal:#4fc0c8;--blue:#2b93d6;--up:#5bd39c;--dn:#ff8078;--glow:rgba(79,192,200,.13);--shade:rgba(2,5,8,.7);--star:79,192,200}
html[data-theme=light]{color-scheme:light;--bg:#f4f7f8;--bg2:#ffffff;--ink:#0b151b;--dim:#4b5d68;--line:rgba(11,21,27,.12);
--card:linear-gradient(160deg,rgba(255,255,255,.96),rgba(255,255,255,.78));--head:rgba(244,247,248,.78);
--lime:#557a0c;--teal:#0b7a83;--blue:#11619d;--up:#0a7d3c;--dn:#b42318;--glow:rgba(11,122,131,.09);--shade:rgba(10,20,26,.45);--star:11,122,131}
:root{--grad:linear-gradient(100deg,var(--lime) 0%,var(--teal) 48%,var(--blue) 100%)}
*{box-sizing:border-box}
html{scroll-behavior:smooth}html.rm{scroll-behavior:auto}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 var(--sans);-webkit-font-smoothing:antialiased;
transition:background-color .5s var(--ease),color .5s var(--ease);min-height:100vh;display:flex;flex-direction:column}
#stars{position:fixed;inset:0;width:100%;height:100%;z-index:-1;pointer-events:none;opacity:.85}
a{color:var(--teal);text-decoration-thickness:1px;text-underline-offset:3px}
a:hover{color:var(--ink)}
:focus-visible{outline:2px solid var(--teal);outline-offset:3px;border-radius:6px}
.skip{position:absolute;left:-999px;top:.5rem;background:var(--bg2);padding:.4rem .8rem;border-radius:8px;z-index:60}.skip:focus{left:.5rem}

/* header */
.top{position:sticky;top:0;z-index:40;display:flex;align-items:center;gap:1rem;padding:.75rem clamp(1rem,3vw,2rem);
background:var(--head);backdrop-filter:blur(14px) saturate(140%);-webkit-backdrop-filter:blur(14px) saturate(140%);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:.55rem;color:var(--ink);text-decoration:none;font-weight:600;letter-spacing:-.01em;white-space:nowrap}
.brand:hover{color:var(--ink)}
.mark{width:22px;height:22px;border-radius:50%;background:conic-gradient(from 200deg,var(--lime),var(--teal),var(--blue),var(--lime));
-webkit-mask:radial-gradient(circle,transparent 5px,#000 6px);mask:radial-gradient(circle,transparent 5px,#000 6px);animation:spin 14s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
h1 .g,h3 .g{white-space:nowrap}
.g{background:var(--grad);-webkit-background-clip:text;background-clip:text;color:transparent}
.nav{display:flex;gap:.25rem;margin-left:auto;overflow-x:auto;scrollbar-width:none}.nav::-webkit-scrollbar{display:none}
.nav a{font:500 .74rem/1 var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--dim);text-decoration:none;
padding:.6rem .7rem;border-radius:999px;white-space:nowrap;position:relative;transition:color .3s,background-color .3s}
.nav a:hover{color:var(--ink);background:var(--glow)}
.nav a[aria-current=page]{color:var(--ink)}
.nav a[aria-current=page]::after{content:"";position:absolute;left:.7rem;right:.7rem;bottom:.25rem;height:1.5px;background:var(--grad);border-radius:2px}
.actions{display:flex;gap:.5rem;align-items:center}
.btn{font:500 .74rem/1 var(--mono);letter-spacing:.14em;text-transform:uppercase;border:0;border-radius:999px;padding:.7rem 1.05rem;cursor:pointer;
color:#04080c;background:var(--grad);transition:transform .35s var(--ease),box-shadow .35s;white-space:nowrap}
.btn:hover{transform:translateY(-2px) scale(1.02);box-shadow:0 10px 36px -10px var(--teal)}
html[data-theme=light] .btn:not(.ghost){color:#fff}
.btn.ghost{background:transparent;color:var(--ink);border:1px solid var(--line)}
.btn.ghost:hover{border-color:var(--teal);box-shadow:0 10px 30px -14px var(--teal)}
.icon{width:38px;height:38px;display:grid;place-items:center;border-radius:50%;border:1px solid var(--line);background:transparent;color:var(--ink);cursor:pointer;
transition:border-color .3s,transform .5s var(--ease)}
.icon:hover{border-color:var(--teal);transform:rotate(-20deg)}
.icon svg{width:18px;height:18px}
html[data-theme=dark] .sun{display:none}html[data-theme=light] .moon{display:none}
#tour-btn.new{animation:ping 2.6s var(--ease) 1.2s 3}
@keyframes ping{0%{box-shadow:0 0 0 0 rgba(79,192,200,.55)}70%{box-shadow:0 0 0 14px rgba(79,192,200,0)}100%{box-shadow:0 0 0 0 rgba(79,192,200,0)}}

/* layout */
main{width:100%;max-width:74rem;margin:0 auto;padding:clamp(1.2rem,3vw,2.2rem) clamp(1rem,3vw,2rem) 3rem;flex:1}
.banner{display:flex;align-items:center;gap:.6rem;font:400 .78rem/1.5 var(--mono);letter-spacing:.04em;color:var(--dim);
border:1px solid var(--line);border-radius:14px;padding:.5rem .95rem;width:fit-content;max-width:100%;background:var(--card)}
.dot{width:7px;height:7px;border-radius:50%;background:var(--up);flex:none;box-shadow:0 0 0 0 var(--up);animation:beat 2.4s ease-in-out infinite}
@keyframes beat{50%{box-shadow:0 0 0 5px transparent;opacity:.55}}
.alert{margin:-.4rem 0 1.4rem;padding:.75rem 1rem;border-radius:14px;border:1px solid var(--dn);
background:color-mix(in srgb,var(--dn) 12%,transparent);color:var(--ink);font-size:.92rem;line-height:1.5}
.stamp.ready{border-style:dashed}
.eyebrow{font:500 .72rem/1 var(--mono);letter-spacing:.2em;text-transform:uppercase;color:var(--teal);margin:2rem 0 .7rem}
h1{font-size:clamp(2rem,4.6vw,3.5rem);line-height:1.05;letter-spacing:-.03em;font-weight:560;margin:0 0 .9rem;max-width:20ch}
.lead{color:var(--dim);font-size:1.05rem;max-width:60ch;margin:0 0 1.8rem}
h2{font-size:clamp(1.15rem,2vw,1.45rem);letter-spacing:-.015em;font-weight:560;margin:2.6rem 0 .9rem;display:flex;align-items:center;gap:.7rem}
h2::before{content:"";width:18px;height:2px;border-radius:2px;background:var(--grad);flex:none}
p{max-width:75ch}.mut{color:var(--dim)}.empty{color:var(--dim);padding:.4rem 0;font-style:italic}
.up{color:var(--up)}.dn{color:var(--dn)}.ok{color:var(--up);font-weight:600}.bad{color:var(--dn);font-weight:600}
section{scroll-margin-top:5rem}

/* glow surfaces: tiles, cards, tables */
.tile,.card,.tw,.slip{position:relative;background:var(--card);border:1px solid var(--line);border-radius:var(--r);
transition:border-color .4s,transform .45s var(--ease),box-shadow .45s}
.tile::after,.card::after,.slip::after{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;opacity:0;transition:opacity .4s;
background:radial-gradient(380px circle at var(--mx,50%) var(--my,0%),var(--glow),transparent 60%)}
.tile:hover,.card:hover{border-color:color-mix(in srgb,var(--teal) 45%,transparent);transform:translateY(-4px)}
.tile:hover::after,.card:hover::after,.slip:hover::after{opacity:1}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr));gap:.8rem}
.tile{padding:1rem 1.1rem}
.tile .k{font:500 .68rem/1.4 var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--dim)}
.tile .k+.k,.tile .v+.k{letter-spacing:.04em;text-transform:none;font-size:.74rem;margin-top:.2rem}
.tile .v{font-size:1.6rem;font-weight:560;letter-spacing:-.02em;margin-top:.35rem;font-variant-numeric:tabular-nums}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(16rem,1fr));gap:1rem}
.card{display:flex;flex-direction:column;gap:.6rem;padding:1.4rem;color:var(--dim);text-decoration:none;min-height:11rem}
.card b{color:var(--ink);font-size:1.2rem;font-weight:560;letter-spacing:-.01em}
.card .go{margin-top:auto;font:500 .7rem/1 var(--mono);letter-spacing:.16em;text-transform:uppercase;color:var(--teal);display:flex;gap:.4rem;align-items:center}
.card .go i{font-style:normal;transition:transform .4s var(--ease)}.card:hover .go i{transform:translateX(5px)}
.card:hover{color:var(--dim)}
.tw{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.9rem}
th,td{padding:.65rem .8rem;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
tr:last-child td{border-bottom:0}
th{font:500 .66rem/1.3 var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--dim);white-space:nowrap;position:sticky;top:0;background:var(--bg2)}
tbody tr,table tr{transition:background-color .25s}
tr:hover td{background:var(--glow)}
td.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
ul{padding-left:1.2rem}li{margin:.25rem 0}li::marker{color:var(--teal)}
.chartbox{padding:1rem 1.1rem .4rem}
.chart{width:100%;height:auto;max-height:260px}.chart .port{fill:none;stroke:var(--teal);stroke-width:2.2;stroke-linecap:round}
.chart .spy{fill:none;stroke:var(--dim);stroke-width:1.5;stroke-dasharray:4 4}.chart .zero{stroke:var(--line)}.chart .ax{font:10px var(--mono);fill:var(--dim)}

/* submission footer */
.foot{border-top:1px solid var(--line);margin-top:2rem;padding:2.4rem clamp(1rem,3vw,2rem) 2rem}
.foot .in{max-width:74rem;margin:0 auto}
.slip{padding:clamp(1.2rem,3vw,2rem);display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1.4fr);gap:1.5rem 2.5rem;overflow:hidden}
.slip::before{content:"";position:absolute;inset:0 0 auto 0;height:3px;background:var(--grad)}
.slip h3{font-size:clamp(1.3rem,2.6vw,1.8rem);line-height:1.15;letter-spacing:-.02em;font-weight:560;margin:.3rem 0 .6rem}
.slip .eyebrow{margin:0}
.stamp{display:inline-flex;align-items:center;gap:.45rem;font:500 .68rem/1 var(--mono);letter-spacing:.16em;text-transform:uppercase;
color:var(--up);border:1px solid color-mix(in srgb,var(--up) 45%,transparent);border-radius:999px;padding:.45rem .7rem;margin-top:.4rem}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(13rem,1fr));gap:1rem 1.5rem;margin:0}
.facts div{border-left:1px solid var(--line);padding-left:.9rem}
.facts dt{font:500 .64rem/1.4 var(--mono);letter-spacing:.16em;text-transform:uppercase;color:var(--dim)}
.facts dd{margin:.25rem 0 0;font-size:.95rem}
.fine{display:flex;flex-wrap:wrap;justify-content:space-between;gap:.6rem 1.5rem;margin-top:1.2rem;font:400 .74rem/1.5 var(--mono);color:var(--dim);letter-spacing:.03em}
@media (max-width:760px){.slip{grid-template-columns:1fr}.top{flex-wrap:wrap;gap:.6rem}.nav{order:3;width:100%;margin-left:0}.actions{margin-left:auto}
#tour-btn .long{display:none}}

/* motion */
.js:not(.rm) [data-reveal]{opacity:0;transform:translateY(18px);transition:opacity .8s var(--ease),transform .8s var(--ease);transition-delay:var(--d,0s)}
.js:not(.rm) [data-reveal].in{opacity:1;transform:none}
.js:not(.rm) h1.rise{animation:rise 1s var(--ease) both}
@keyframes rise{from{clip-path:inset(0 0 100% 0);transform:translateY(.4em)}to{clip-path:inset(0 0 -10% 0);transform:none}}
.rm *,.rm *::before,.rm *::after{animation:none!important;transition-duration:.01ms!important}

/* tour */
.tour-spot{position:fixed;z-index:70;border-radius:16px;pointer-events:none;box-shadow:0 0 0 9999px var(--shade),0 0 0 2px var(--teal);
transition:all .45s var(--ease)}
.tour-card{position:fixed;z-index:71;width:min(22rem,calc(100vw - 2rem));background:var(--bg2);color:var(--ink);border:1px solid var(--line);
border-radius:16px;padding:1.1rem 1.2rem 1rem;box-shadow:0 24px 60px -20px rgba(0,0,0,.55);transition:top .45s var(--ease),left .45s var(--ease),opacity .3s}
.tour-card .eyebrow{margin:0 0 .5rem}
.tour-card p{margin:0 0 1rem;font-size:.95rem;line-height:1.55}
.tour-card .row{display:flex;gap:.5rem;align-items:center}
.tour-card .row .sp{margin-left:auto}
.tour-bar{height:2px;background:var(--line);border-radius:2px;margin:-.3rem 0 .9rem;overflow:hidden}
.tour-bar i{display:block;height:100%;background:var(--grad);transition:width .45s var(--ease)}
.tour-x{background:none;border:0;color:var(--dim);font:500 .68rem/1 var(--mono);letter-spacing:.14em;text-transform:uppercase;cursor:pointer;padding:.5rem}
.tour-x:hover{color:var(--ink)}
@media print{#stars,.top,.tour-spot,.tour-card{display:none}}
"""

JS = r"""
(function(){
var d=document.documentElement, reduce=d.classList.contains('rm');

/* theme switch */
var tb=document.getElementById('theme-btn');
function label(){if(tb)tb.setAttribute('aria-label',d.dataset.theme==='dark'?'Switch to light mode':'Switch to dark mode')}
label();
if(tb)tb.addEventListener('click',function(){d.dataset.theme=d.dataset.theme==='dark'?'light':'dark';try{localStorage.setItem('al-theme',d.dataset.theme)}catch(e){}label();stars.recolor()});

/* current page in the nav */
var here=location.pathname.replace(/\/+$/,'')||'/';
document.querySelectorAll('.nav a').forEach(function(a){if((a.getAttribute('href')||'')===here)a.setAttribute('aria-current','page')});

/* nav text scramble on hover */
var GL='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/<>_';
document.querySelectorAll('.nav a').forEach(function(a){
 var orig=a.textContent;a.setAttribute('aria-label',orig);var busy=false;
 a.addEventListener('mouseenter',function(){if(reduce||busy)return;busy=true;var f=0,n=orig.length;
  (function step(){var done=Math.floor(f/2);a.textContent=orig.split('').map(function(c,i){return i<done||c===' '?c:GL[Math.floor(Math.random()*GL.length)]}).join('');
   f++;if(done<n)requestAnimationFrame(step);else{a.textContent=orig;busy=false}})()});
});

/* cursor glow on surfaces */
document.addEventListener('pointermove',function(e){var el=e.target.closest&&e.target.closest('.tile,.card,.slip');if(!el)return;
 var r=el.getBoundingClientRect();el.style.setProperty('--mx',(e.clientX-r.left)+'px');el.style.setProperty('--my',(e.clientY-r.top)+'px')},{passive:true});

/* scroll reveal (with a gentle stagger inside grids) */
var targets=document.querySelectorAll('main > *:not(h1):not(script), main section > *, .grid > .tile, .cards > .card, .foot .slip');
targets.forEach(function(el){el.setAttribute('data-reveal','')});
document.querySelectorAll('.grid,.cards').forEach(function(g){Array.prototype.forEach.call(g.children,function(c,i){c.style.setProperty('--d',(i*0.06)+'s')})});
var h1=document.querySelector('main h1');if(h1)h1.classList.add('rise');
if('IntersectionObserver' in window&&!reduce){
 var io=new IntersectionObserver(function(es){es.forEach(function(x){if(x.isIntersecting){x.target.classList.add('in');io.unobserve(x.target);if(x.target.classList.contains('tile'))count(x.target)}})},{rootMargin:'0px 0px -6% 0px'});
 targets.forEach(function(el){io.observe(el)});
}else{targets.forEach(function(el){el.classList.add('in')})}

/* numbers count up once, then show the exact original text */
function count(tile){var v=tile.querySelector('.v');if(!v||reduce)return;var txt=v.textContent.trim();
 var m=txt.match(/^([+\-]?)(\$?)([\d,]+(?:\.\d+)?)(%?)$/);if(!m)return;var target=parseFloat(m[3].replace(/,/g,''));if(!isFinite(target)||target===0)return;
 var dec=(m[3].split('.')[1]||'').length,t0=performance.now(),dur=900;
 (function f(t){var p=Math.min(1,(t-t0)/dur),e=1-Math.pow(1-p,3),n=target*e;
  v.textContent=m[1]+m[2]+n.toLocaleString('en-US',{minimumFractionDigits:dec,maximumFractionDigits:dec})+m[4];
  if(p<1)requestAnimationFrame(f);else v.textContent=txt})(t0)}

/* chart line draws itself */
document.querySelectorAll('.chart .port').forEach(function(p){if(reduce||!p.getTotalLength)return;var L=p.getTotalLength();
 p.style.strokeDasharray=L;p.style.strokeDashoffset=L;p.getBoundingClientRect();p.style.transition='stroke-dashoffset 1.6s cubic-bezier(.22,1,.36,1) .3s';p.style.strokeDashoffset=0});

/* quiet star field */
var stars=(function(){var c=document.getElementById('stars');if(!c||!c.getContext)return{recolor:function(){}};
 var x=c.getContext('2d'),W,H,P=[],dpr=Math.min(2,window.devicePixelRatio||1),rgb='79,192,200',mx=0,my=0,run=true;
 function col(){rgb=(getComputedStyle(d).getPropertyValue('--star')||'79,192,200').trim()}
 function size(){W=c.width=innerWidth*dpr;H=c.height=innerHeight*dpr;var n=Math.min(170,Math.round(innerWidth*innerHeight/9000));P=[];
  for(var i=0;i<n;i++)P.push({x:Math.random()*W,y:Math.random()*H,r:(Math.random()*1.1+.25)*dpr,s:Math.random()*.12+.02,a:Math.random(),t:Math.random()*.012+.003,z:Math.random()})}
 function draw(){x.clearRect(0,0,W,H);for(var i=0;i<P.length;i++){var p=P[i];
  if(!reduce){p.y-=p.s*dpr;p.a+=p.t;if(p.y<-4){p.y=H+4;p.x=Math.random()*W}}
  var al=(.25+.55*Math.abs(Math.sin(p.a)))*(d.dataset.theme==='light'?.45:1);
  x.beginPath();x.arc(p.x+mx*p.z*12*dpr,p.y+my*p.z*12*dpr,p.r,0,6.283);x.fillStyle='rgba('+rgb+','+al.toFixed(3)+')';x.fill()}
  if(run&&!reduce)requestAnimationFrame(draw)}
 col();size();draw();
 addEventListener('resize',function(){size();if(reduce)draw()});
 addEventListener('pointermove',function(e){mx=e.clientX/innerWidth-.5;my=e.clientY/innerHeight-.5},{passive:true});
 document.addEventListener('visibilitychange',function(){var was=run;run=!document.hidden;if(run&&!was&&!reduce)requestAnimationFrame(draw)});
 return{recolor:function(){col();if(reduce)draw()}}})();

/* guided tour: every element with data-tour, in page order */
var btn=document.getElementById('tour-btn');
try{if(!localStorage.getItem('al-toured')&&btn)btn.classList.add('new')}catch(e){}
var steps=[],i=0,spot,card,open=false;
function visible(el){var r=el.getBoundingClientRect();return r.width>0&&r.height>0}
function place(){if(!open)return;var el=steps[i],r=el.getBoundingClientRect(),pad=8;
 spot.style.top=(r.top-pad)+'px';spot.style.left=(r.left-pad)+'px';spot.style.width=(r.width+pad*2)+'px';spot.style.height=(r.height+pad*2)+'px';
 var cw=card.offsetWidth,ch=card.offsetHeight,top=r.bottom+16;if(top+ch>innerHeight-12)top=Math.max(12,r.top-ch-16);
 if(top<12)top=Math.min(innerHeight-ch-12,Math.max(12,r.top+16));
 var left=Math.min(Math.max(12,r.left),innerWidth-cw-12);card.style.top=top+'px';card.style.left=left+'px'}
function show(k){i=k;var el=steps[i];var r=el.getBoundingClientRect();
 if(r.top<80||r.bottom>innerHeight-40)el.scrollIntoView({block:r.height>innerHeight*.6?'start':'center',behavior:reduce?'auto':'smooth'});
 card.querySelector('.eyebrow').textContent='Step '+(i+1)+' of '+steps.length;
 card.querySelector('p').textContent=el.getAttribute('data-tour');
 card.querySelector('.tour-bar i').style.width=((i+1)/steps.length*100)+'%';
 card.querySelector('[data-k=back]').style.visibility=i?'visible':'hidden';
 var nx=card.querySelector('[data-k=next]');nx.textContent=i===steps.length-1?'Finish':'Next';nx.focus({preventScroll:true});
 place();setTimeout(place,350);setTimeout(place,750)}
function start(){steps=Array.prototype.filter.call(document.querySelectorAll('[data-tour]'),visible);if(!steps.length)return;open=true;
 try{localStorage.setItem('al-toured','1')}catch(e){}if(btn)btn.classList.remove('new');
 spot=document.createElement('div');spot.className='tour-spot';
 card=document.createElement('div');card.className='tour-card';card.setAttribute('role','dialog');card.setAttribute('aria-modal','true');card.setAttribute('aria-label','Guided tour');
 card.innerHTML='<div class="eyebrow"></div><div class="tour-bar"><i></i></div><p aria-live="polite"></p><div class="row"><button class="tour-x" type="button" data-k="end">Skip</button><span class="sp"></span><button class="btn ghost" type="button" data-k="back">Back</button><button class="btn" type="button" data-k="next">Next</button></div>';
 document.body.appendChild(spot);document.body.appendChild(card);
 card.addEventListener('click',function(e){var k=e.target.getAttribute('data-k');if(k==='next'){i<steps.length-1?show(i+1):end()}else if(k==='back'&&i>0){show(i-1)}else if(k==='end'){end()}});
 show(0)}
function end(){open=false;if(spot)spot.remove();if(card)card.remove();if(btn)btn.focus({preventScroll:true})}
if(btn)btn.addEventListener('click',function(){open?end():start()});
addEventListener('keydown',function(e){if(!open)return;if(e.key==='Escape')end();else if(e.key==='ArrowRight'&&i<steps.length-1)show(i+1);else if(e.key==='ArrowLeft'&&i>0)show(i-1)});
addEventListener('resize',place);addEventListener('scroll',place,{passive:true});
})();
"""
