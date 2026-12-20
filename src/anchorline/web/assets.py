"""Dashboard styling and behaviour, inlined into every page (one request, nothing to deploy separately).

Design: near-black canvas, Inter throughout (light weights, tight tracking for headlines, tabular figures for
numbers), one soft mint accent, a floating pill navigation, a live ticker strip, a glassy floating mark in the
hero, text that lights up word by word as it scrolls into view, and hover states that roll text and slide
arrows. Everything is progressive: with JavaScript off, or with "reduce motion" on, every page is fully
readable and static. No external scripts; only Google Fonts (with system-font fallbacks).
"""

THEME_BOOT = """(function(){var d=document.documentElement;d.classList.add('js');
try{var t=localStorage.getItem('al-theme');if(t!=='light'&&t!=='dark'){t=matchMedia('(prefers-color-scheme: light)').matches?'light':'dark'}d.dataset.theme=t}catch(e){d.dataset.theme='dark'}
try{if(matchMedia('(prefers-reduced-motion: reduce)').matches)d.classList.add('rm')}catch(e){}})();"""

CSS = r"""
:root{--r:14px;--ease:cubic-bezier(.16,1,.3,1);
--sans:"Inter",ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;--mono:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace}
html[data-theme=dark]{color-scheme:dark;--bg:#000;--bg2:#0c0c0c;--ink:#f5f5f2;--dim:#a3a39d;--faint:#5c5c58;--line:rgba(245,245,242,.11);
--card:#080808;--card2:#111110;--head:rgba(14,14,13,.72);--accent:#d9fece;--accent-ink:#000;--g:#9ff0b6;
--up:#8be8a8;--dn:#ff8f80;--glow:rgba(217,254,206,.07);--shade:rgba(0,0,0,.72);--orb1:rgba(110,231,160,.20);--orb2:rgba(56,140,170,.16)}
html[data-theme=light]{color-scheme:light;--bg:#f6f6f2;--bg2:#ffffff;--ink:#0b0b0a;--dim:#55554f;--faint:#9a9a93;--line:rgba(11,11,10,.11);
--card:#ffffff;--card2:#fbfbf8;--head:rgba(255,255,255,.78);--accent:#0b0b0a;--accent-ink:#d9fece;--g:#16794a;
--up:#0f7a3f;--dn:#b42318;--glow:rgba(22,121,74,.06);--shade:rgba(10,10,10,.45);--orb1:rgba(22,160,90,.16);--orb2:rgba(30,110,160,.12)}
*{box-sizing:border-box}
html{scroll-behavior:smooth}html.rm{scroll-behavior:auto}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 var(--sans);font-feature-settings:"cv11","ss01";-webkit-font-smoothing:antialiased;
transition:background-color .5s var(--ease),color .5s var(--ease);min-height:100vh;display:flex;flex-direction:column;overflow-x:clip}
html{overflow-x:clip}
a{color:var(--g);text-decoration-thickness:1px;text-underline-offset:3px;transition:color .24s var(--ease)}
a:hover{color:var(--ink)}
:focus-visible{outline:2px solid var(--g);outline-offset:3px;border-radius:6px}
.skip{position:absolute;left:-999px;top:.5rem;background:var(--bg2);padding:.4rem .8rem;border-radius:8px;z-index:60}.skip:focus{left:.5rem}
.g{color:var(--g)}
h1 .g,h3 .g{white-space:nowrap}

/* ticker */
.ticker{position:relative;z-index:41;display:flex;align-items:center;height:36px;border-bottom:1px solid var(--line);background:var(--bg);overflow:hidden;font-size:.8rem}
.ticker .live{flex:none;display:flex;align-items:center;gap:.45rem;padding:0 .9rem 0 clamp(.8rem,2vw,1.4rem);height:100%;border-right:1px solid var(--line);
font-weight:600;letter-spacing:.08em;text-transform:uppercase;font-size:.68rem;color:var(--ink);background:var(--bg)}
.ticker .rail{flex:1;overflow:hidden;-webkit-mask:linear-gradient(90deg,transparent,#000 4%,#000 96%,transparent);mask:linear-gradient(90deg,transparent,#000 4%,#000 96%,transparent)}
.ticker .track{display:flex;width:max-content;animation:tick var(--tick-dur,60s) linear infinite}
.ticker:hover .track,.ticker:focus-within .track{animation-play-state:paused}
.ticker ul{display:flex;margin:0;padding:0;list-style:none}
.ticker li{display:flex;align-items:center;gap:.5rem;padding:0 1.4rem;margin:0;white-space:nowrap;color:var(--dim);border-right:1px solid var(--line);line-height:36px}
.ticker li b{color:var(--ink);font-weight:500}
.ticker li .up{color:var(--up)}.ticker li .dn{color:var(--dn)}
.ticker li a{color:var(--dim);text-decoration:none}.ticker li a:hover{color:var(--ink);text-decoration:underline}
@keyframes tick{to{transform:translateX(-50%)}}
.rm .ticker .rail,.nojs-ticker .ticker .rail{overflow-x:auto}
.rm .ticker .track{animation:none}.rm .ticker .track ul+ul{display:none}

/* floating pill header */
.top{position:sticky;top:12px;z-index:40;display:flex;align-items:center;gap:.35rem;width:fit-content;max-width:calc(100% - 1.5rem);
margin:12px auto 0;padding:.35rem .4rem .35rem .85rem;border:1px solid var(--line);border-radius:14px;background:var(--head);
backdrop-filter:blur(16px) saturate(150%);-webkit-backdrop-filter:blur(16px) saturate(150%);box-shadow:0 10px 40px -18px rgba(0,0,0,.55)}
.brand{display:flex;align-items:center;gap:.5rem;color:var(--ink);text-decoration:none;font-weight:600;letter-spacing:-.02em;white-space:nowrap;padding-right:.7rem;margin-right:.2rem;border-right:1px solid var(--line)}
.brand:hover{color:var(--ink)}
.brand .g{font-weight:400}
.mark{width:18px;height:18px;flex:none;background:var(--g);-webkit-mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath d='M12 0c.8 6.4 5.6 11.2 12 12-6.4.8-11.2 5.6-12 12-.8-6.4-5.6-11.2-12-12C6.4 11.2 11.2 6.4 12 0z'/%3E%3C/svg%3E") center/contain no-repeat;
mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath d='M12 0c.8 6.4 5.6 11.2 12 12-6.4.8-11.2 5.6-12 12-.8-6.4-5.6-11.2-12-12C6.4 11.2 11.2 6.4 12 0z'/%3E%3C/svg%3E") center/contain no-repeat;
transition:transform .8s var(--ease)}
.brand:hover .mark{transform:rotate(90deg)}
.nav{display:flex;gap:.1rem;overflow-x:auto;scrollbar-width:none}.nav::-webkit-scrollbar{display:none}
.nav a{font:500 .88rem/1 var(--sans);color:var(--dim);text-decoration:none;padding:.6rem .75rem;border-radius:9px;white-space:nowrap;
transition:color .24s var(--ease),background-color .24s var(--ease)}
.nav a:hover{color:var(--ink);background:var(--glow)}
.nav a[aria-current=page]{color:var(--ink);background:var(--card2);box-shadow:inset 0 0 0 1px var(--line)}
.actions{display:flex;gap:.35rem;align-items:center;padding-left:.35rem}

/* rolling text on hover: JS wraps labels as <span class="roll" data-t="...">...</span> */
.roll{display:inline-block;position:relative;overflow:hidden;vertical-align:top;line-height:1.15}
.roll>i{display:inline-block;font-style:normal;transition:transform .5s var(--ease)}
.roll>i::after{content:attr(data-t);position:absolute;left:0;top:100%}
a:hover .roll>i,button:hover .roll>i{transform:translateY(-100%)}

.btn{display:inline-flex;align-items:center;gap:.6rem;font:500 .92rem/1 var(--sans);border:0;border-radius:9px;padding:.85rem 1.1rem;cursor:pointer;text-decoration:none;
color:var(--accent-ink);background:var(--accent);transition:background-color .24s var(--ease),color .24s var(--ease),scale .24s var(--ease);white-space:nowrap}
.btn:hover{color:var(--accent-ink);background:color-mix(in srgb,var(--accent) 82%,#fff)}
html[data-theme=light] .btn:not(.ghost):hover{background:#262624}
.btn:active{scale:.97}
.btn .arr{display:inline-block;transition:transform .45s var(--ease)}
.btn:hover .arr{transform:translate(2px,-2px)}
.btn.ghost{background:transparent;color:var(--ink);padding:.85rem .3rem;border-radius:0;box-shadow:inset 0 -1px 0 var(--line)}
.btn.ghost:hover{color:var(--ink);box-shadow:inset 0 -1px 0 var(--ink)}
.btn.sm{font-size:.82rem;padding:.6rem .85rem}
.icon{width:36px;height:36px;display:grid;place-items:center;border-radius:9px;border:0;background:transparent;color:var(--dim);cursor:pointer;
transition:color .24s,background-color .24s,transform .6s var(--ease)}
.icon:hover{color:var(--ink);background:var(--glow);transform:rotate(-25deg)}
.icon svg{width:17px;height:17px}
html[data-theme=dark] .sun{display:none}html[data-theme=light] .moon{display:none}
#tour-btn.new{animation:ping 2.6s var(--ease) 1.2s 3}
@keyframes ping{0%{box-shadow:0 0 0 0 rgba(159,240,182,.5)}70%{box-shadow:0 0 0 12px rgba(159,240,182,0)}100%{box-shadow:0 0 0 0 rgba(159,240,182,0)}}

/* layout */
main{width:100%;max-width:76rem;margin:0 auto;padding:clamp(1.6rem,4vw,3rem) clamp(1rem,3.5vw,2.5rem) 4rem;flex:1;position:relative}
.banner{display:flex;align-items:center;gap:.6rem;font-size:.8rem;line-height:1.5;color:var(--dim);margin:0 0 1rem;max-width:none}
.dot{width:7px;height:7px;border-radius:50%;background:var(--up);flex:none;box-shadow:0 0 0 0 var(--up);animation:beat 2.4s ease-in-out infinite}
@keyframes beat{50%{box-shadow:0 0 0 5px transparent;opacity:.55}}
.alert{margin:0 0 1.4rem;padding:.8rem 1rem;border-radius:12px;border:1px solid var(--dn);
background:color-mix(in srgb,var(--dn) 10%,transparent);color:var(--ink);font-size:.92rem;line-height:1.5}
.eyebrow{font-size:.78rem;font-weight:500;letter-spacing:.12em;text-transform:uppercase;color:var(--dim);margin:2.2rem 0 1rem;display:flex;align-items:center;gap:.55rem}
.eyebrow::before{content:"";width:6px;height:6px;border-radius:1px;background:var(--g);transform:rotate(45deg);flex:none}
h1{font-size:clamp(2.5rem,6.4vw,4.6rem);line-height:1;letter-spacing:-.045em;font-weight:300;margin:0 0 1.2rem;max-width:16ch}
.lead{color:var(--dim);font-size:clamp(1.05rem,1.6vw,1.25rem);line-height:1.5;letter-spacing:-.01em;max-width:52ch;margin:0 0 2rem}
.lead strong{color:var(--ink);font-weight:500}
h2{font-size:clamp(1.35rem,2.4vw,1.85rem);letter-spacing:-.03em;font-weight:400;line-height:1.15;margin:3.2rem 0 1.1rem}
h3{font-weight:400;letter-spacing:-.02em}
p{max-width:75ch}.mut{color:var(--dim)}.empty{color:var(--dim);padding:.4rem 0}
.mono{font-family:var(--mono);font-size:.78em}
.up{color:var(--up)}.dn{color:var(--dn)}.ok{color:var(--up);font-weight:500}.bad{color:var(--dn);font-weight:500}
section{scroll-margin-top:6rem}
code{font-family:var(--mono);font-size:.86em;background:var(--card2);border:1px solid var(--line);border-radius:6px;padding:.08rem .35rem}

/* hero */
.hero{position:relative;min-height:min(78vh,44rem);display:flex;flex-direction:column;justify-content:center;padding:1rem 0 0}
.hero h1{font-size:clamp(3rem,8.6vw,6.4rem);max-width:12ch;margin-bottom:1.4rem;position:relative;z-index:1}
.hero .lead{position:relative;z-index:1;margin-bottom:2.2rem}
.cta{display:flex;flex-wrap:wrap;gap:.6rem 1.6rem;align-items:center;position:relative;z-index:1}
.orb{position:absolute;right:-6%;top:50%;width:min(46vw,34rem);aspect-ratio:1;translate:0 -50%;z-index:0;pointer-events:none}
.orb::before{content:"";position:absolute;inset:-12%;border-radius:50%;background:radial-gradient(circle at 45% 40%,var(--orb1),transparent 62%),radial-gradient(circle at 65% 70%,var(--orb2),transparent 60%);filter:blur(20px);animation:breathe 9s ease-in-out infinite}
.orb svg{position:absolute;inset:18%;width:64%;height:64%;transform:translate(var(--px,0),var(--py,0)) rotate(var(--rot,0deg));transition:transform 1.2s var(--ease);filter:drop-shadow(0 30px 60px rgba(0,0,0,.45))}
.orb .float{animation:float 8s ease-in-out infinite;transform-origin:center;transform-box:fill-box}
@keyframes float{50%{transform:translateY(-14px) rotate(6deg)}}
@keyframes breathe{50%{transform:scale(1.08);opacity:.8}}
.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));margin-top:clamp(2.5rem,6vh,4rem);border-top:1px solid var(--line);position:relative;z-index:1}
.stat{padding:1.2rem 1.2rem .4rem 0;border-right:1px solid var(--line);min-width:0;container-type:inline-size}
.stat+.stat{padding-left:1.2rem}.stat:last-child{border-right:0}
.stat .v{font-size:clamp(1.8rem,3.6vw,2.8rem);font-size:min(clamp(1.2rem,3.6vw,2.8rem),15cqi);white-space:nowrap;font-weight:300;letter-spacing:-.04em;line-height:1.1;font-variant-numeric:tabular-nums}
.stat .k{color:var(--dim);font-size:.88rem;margin-top:.35rem;line-height:1.35}

/* statement: words light up as it scrolls through */
.statement{font-size:clamp(1.6rem,3.8vw,3rem);line-height:1.18;letter-spacing:-.035em;font-weight:300;max-width:24ch;margin:clamp(4rem,12vh,8rem) auto;text-align:center}
.statement .w{transition:color .35s var(--ease)}
.js:not(.rm) .statement .w{color:var(--faint)}
.js:not(.rm) .statement .w.on{color:var(--ink)}
.js:not(.rm) .statement .w.on.g{color:var(--g)}

/* surfaces */
.tile,.card,.tw,.slip{position:relative;background:var(--card);border:1px solid var(--line);border-radius:var(--r);
transition:border-color .4s var(--ease),background-color .4s var(--ease),transform .5s var(--ease)}
.tile::after,.card::after{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;opacity:0;transition:opacity .4s;
background:radial-gradient(420px circle at var(--mx,50%) var(--my,0%),var(--glow),transparent 60%)}
.tile:hover,.card:hover{border-color:color-mix(in srgb,var(--ink) 22%,transparent);background:var(--card2)}
.tile:hover::after,.card:hover::after{opacity:1}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr));gap:.7rem}
.tile{padding:1.05rem 1.15rem 1.1rem;min-width:0;container-type:inline-size}
.tile .k{font-size:.82rem;color:var(--dim);line-height:1.4}
.tile .k+.k,.tile .v+.k{font-size:.8rem;margin-top:.25rem}
.tile .v{font-size:clamp(1.5rem,2.4vw,1.9rem);font-size:min(clamp(1.1rem,2.4vw,1.9rem),14cqi);white-space:nowrap;font-weight:300;letter-spacing:-.035em;margin-top:.3rem;font-variant-numeric:tabular-nums;line-height:1.15}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(16rem,1fr));gap:.7rem}
.card{display:flex;flex-direction:column;gap:.5rem;padding:1.4rem 1.4rem 1.2rem;color:var(--dim);text-decoration:none;min-height:13rem;overflow:hidden}
.card .no{font-size:.8rem;color:var(--faint);font-variant-numeric:tabular-nums}
.card b{color:var(--ink);font-size:clamp(1.5rem,2.4vw,1.9rem);font-weight:300;letter-spacing:-.035em;line-height:1.1;margin-top:2.4rem}
.card span{line-height:1.5}
.card .go{position:absolute;top:1.1rem;right:1.1rem;width:34px;height:34px;border-radius:9px;display:grid;place-items:center;border:1px solid var(--line);color:var(--ink);
transition:background-color .35s var(--ease),color .35s var(--ease),transform .5s var(--ease),border-color .35s}
.card:hover .go{background:var(--accent);color:var(--accent-ink);border-color:transparent;transform:rotate(45deg)}
.card:hover{color:var(--dim)}
.tw{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.92rem}
th,td{padding:.75rem .9rem;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
tr:last-child td{border-bottom:0}
th{font-size:.78rem;font-weight:500;color:var(--dim);white-space:nowrap;position:sticky;top:0;background:var(--card)}
table tr{transition:background-color .2s}
tr:hover td{background:var(--glow)}
td.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
ul,ol{padding-left:1.2rem}li{margin:.3rem 0}li::marker{color:var(--g)}
.chartbox{padding:1rem 1.1rem .4rem}
.chart{width:100%;height:auto;max-height:260px}.chart .port{fill:none;stroke:var(--g);stroke-width:2;stroke-linecap:round}
.chart .spy{fill:none;stroke:var(--dim);stroke-width:1.4;stroke-dasharray:4 4}.chart .zero{stroke:var(--line)}.chart .ax{font:10px var(--sans);fill:var(--dim)}
.chart{color:var(--g)}.chart .area{fill:url(#cfill)}.chart .grid{stroke:var(--line);stroke-dasharray:2 4}.chart .zero{stroke:var(--faint);stroke-width:1}
.chart .dot{fill:var(--g)}.chart .hit{fill:transparent;cursor:crosshair}.chart .hl{stroke:var(--faint);stroke-dasharray:3 3}
.chart .hd{fill:var(--g);stroke:var(--card);stroke-width:2}.chart .hs{fill:var(--dim);stroke:var(--card);stroke-width:2}
.cwrap{position:relative}.ctip{position:absolute;top:0;left:0;pointer-events:none;opacity:0;transition:opacity .12s;background:var(--card2);
border:1px solid var(--line);border-radius:10px;padding:.5rem .65rem;font-size:.8rem;line-height:1.45;white-space:nowrap;box-shadow:0 8px 24px rgba(0,0,0,.25);z-index:3}
.ctip.on{opacity:1}.ctip b{font-weight:600}.ctip .t{color:var(--dim);font-size:.74rem}
.legend{display:flex;flex-wrap:wrap;gap:.4rem 1.1rem;align-items:center;font-size:.8rem;margin:0 0 .5rem}.legend i{display:inline-block;width:18px;height:0;margin-right:.4rem;vertical-align:middle}
.lg-port{border-top:2.5px solid var(--g)}.lg-spy{border-top:2px dashed var(--dim)}.legend .hint{margin-left:auto;font-size:.74rem}
.csum{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:.6rem;margin:0 0 .8rem}
.csum>div{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:.65rem .8rem;display:flex;flex-direction:column;gap:.2rem}
.csum span{font-size:.76rem}.csum b{font-size:1.05rem;font-weight:600}.csum .up,.ctip .up{color:var(--g)}.csum .dn,.ctip .dn{color:#e5484d}

/* submission footer */
.foot{border-top:1px solid var(--line);margin-top:2rem;padding:3rem clamp(1rem,3.5vw,2.5rem) 2rem}
.foot .in{max-width:76rem;margin:0 auto}
.slip{padding:clamp(1.3rem,3vw,2.2rem);display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1.4fr);gap:1.5rem 2.5rem;overflow:hidden}
.slip h3{font-size:clamp(1.5rem,2.8vw,2.1rem);line-height:1.1;letter-spacing:-.035em;font-weight:300;margin:.2rem 0 .7rem}
.slip .eyebrow{margin:0 0 .6rem}
.stamp{display:inline-flex;align-items:center;gap:.45rem;font-size:.78rem;font-weight:500;color:var(--up);
border:1px solid color-mix(in srgb,var(--up) 45%,transparent);border-radius:999px;padding:.4rem .75rem;margin-top:.5rem}
.stamp.ready{border-style:dashed}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(13rem,1fr));gap:1.1rem 1.5rem;margin:0}
.facts div{border-left:1px solid var(--line);padding-left:.9rem}
.facts dt{font-size:.76rem;color:var(--dim)}
.facts dd{margin:.2rem 0 0;font-size:.95rem}
.fine{display:flex;flex-wrap:wrap;justify-content:space-between;gap:.6rem 1.5rem;margin-top:1.2rem;font-size:.78rem;color:var(--dim)}

@media (max-width:860px){.orb{right:-30%;opacity:.55;width:80vw}.stats{grid-template-columns:repeat(2,minmax(0,1fr))}
.stat:nth-child(2){border-right:0}.stat:nth-child(3){padding-left:0}.stat:nth-child(n+3){border-top:1px solid var(--line)}}
@media (max-width:760px){.slip{grid-template-columns:1fr}
.top{flex-wrap:wrap;width:auto;margin:10px .75rem 0;padding:.4rem;gap:.2rem}.brand{border-right:0}.actions{margin-left:auto}
.nav{order:3;width:100%;border-top:1px solid var(--line);padding-top:.3rem}
#tour-btn .long{display:none}.hero{min-height:auto;padding-top:1.5rem}
.orb{top:1rem;translate:0 0;right:-24%;width:64vw;opacity:.3}}

/* motion */
.js:not(.rm) [data-reveal]{opacity:0;transform:translateY(22px);transition:opacity .9s var(--ease),transform .9s var(--ease);transition-delay:var(--d,0s)}
.js:not(.rm) [data-reveal].in{opacity:1;transform:none}
.js:not(.rm) h1 .wd{display:inline-block;animation:up 1.1s var(--ease) both;animation-delay:calc(var(--i)*70ms)}
@keyframes up{from{opacity:0;transform:translateY(.45em);filter:blur(6px)}to{opacity:1;transform:none;filter:none}}
.rm *,.rm *::before,.rm *::after{animation:none!important;transition-duration:.01ms!important}

/* tour */
.tour-spot{position:fixed;z-index:70;border-radius:14px;pointer-events:none;box-shadow:0 0 0 9999px var(--shade),0 0 0 2px var(--g);
transition:all .45s var(--ease)}
.tour-card{position:fixed;z-index:71;width:min(22rem,calc(100vw - 2rem));background:var(--bg2);color:var(--ink);border:1px solid var(--line);
border-radius:14px;padding:1.1rem 1.2rem 1rem;box-shadow:0 24px 60px -20px rgba(0,0,0,.6);transition:top .45s var(--ease),left .45s var(--ease),opacity .3s}
.tour-card .eyebrow{margin:0 0 .6rem}
.tour-card p{margin:0 0 1rem;font-size:.95rem;line-height:1.55}
.tour-card .row{display:flex;gap:.5rem;align-items:center}
.tour-card .row .sp{margin-left:auto}
.tour-bar{height:2px;background:var(--line);border-radius:2px;margin:-.2rem 0 .9rem;overflow:hidden}
.tour-bar i{display:block;height:100%;background:var(--g);transition:width .45s var(--ease)}
.tour-x{background:none;border:0;color:var(--dim);font:500 .85rem/1 var(--sans);cursor:pointer;padding:.5rem}
.tour-x:hover{color:var(--ink)}
@media print{.ticker,.top,.orb,.tour-spot,.tour-card{display:none}}
"""

JS = r"""
(function(){
var d=document.documentElement, reduce=d.classList.contains('rm');

/* theme switch */
var tb=document.getElementById('theme-btn');
function label(){if(tb)tb.setAttribute('aria-label',d.dataset.theme==='dark'?'Switch to light mode':'Switch to dark mode')}
label();
if(tb)tb.addEventListener('click',function(){d.dataset.theme=d.dataset.theme==='dark'?'light':'dark';try{localStorage.setItem('al-theme',d.dataset.theme)}catch(e){}label()});

/* current page in the nav */
var here=location.pathname.replace(/\/+$/,'')||'/';
if(here==='/summary'||here==='/anand')here='/founder';if(here==='/karthik')here='/operator';
document.querySelectorAll('.nav a').forEach(function(a){if((a.getAttribute('href')||'')===here)a.setAttribute('aria-current','page')});

/* rolling labels on hover (nav, buttons) */
if(!reduce)document.querySelectorAll('.nav a, .btn [data-roll]').forEach(function(a){
 var t=a.textContent;if(!t.trim())return;var s=document.createElement('span');s.className='roll';var i=document.createElement('i');i.setAttribute('data-t',t);i.textContent=t;s.appendChild(i);
 a.textContent='';a.appendChild(s)});

/* ticker: duplicate the list for a seamless loop; speed scales with length */
var tk=document.querySelector('.ticker .track');
if(tk){var ul=tk.querySelector('ul');if(ul&&!reduce){var c=ul.cloneNode(true);c.setAttribute('aria-hidden','true');c.querySelectorAll('a').forEach(function(x){x.tabIndex=-1});tk.appendChild(c);
 tk.style.setProperty('--tick-dur',Math.max(30,Math.round(ul.scrollWidth/55))+'s')}}

/* cursor glow on surfaces */
document.addEventListener('pointermove',function(e){var el=e.target.closest&&e.target.closest('.tile,.card');if(!el)return;
 var r=el.getBoundingClientRect();el.style.setProperty('--mx',(e.clientX-r.left)+'px');el.style.setProperty('--my',(e.clientY-r.top)+'px')},{passive:true});

/* hero mark follows the pointer a little */
var orb=document.querySelector('.orb svg');
if(orb&&!reduce)addEventListener('pointermove',function(e){var x=e.clientX/innerWidth-.5,y=e.clientY/innerHeight-.5;
 orb.style.setProperty('--px',(x*28)+'px');orb.style.setProperty('--py',(y*22)+'px');orb.style.setProperty('--rot',(x*10)+'deg')},{passive:true});

/* headline words rise in */
var h1=document.querySelector('main h1');
if(h1&&!reduce){var k=0;Array.prototype.slice.call(h1.childNodes).forEach(function(n){
 if(n.nodeType===3){var f=document.createDocumentFragment();n.textContent.split(/(\s+)/).forEach(function(w){if(!w)return;if(/^\s+$/.test(w)){f.appendChild(document.createTextNode(w));return}
  var s=document.createElement('span');s.className='wd';s.style.setProperty('--i',k++);s.textContent=w;f.appendChild(s)});h1.replaceChild(f,n)}
 else if(n.nodeType===1){n.classList.add('wd');n.style.setProperty('--i',k++)}})}

/* statement: light words up as the block scrolls through the viewport */
var st=document.querySelector('.statement');
if(st&&!reduce){var ws=[];Array.prototype.slice.call(st.childNodes).forEach(function(n){
  var g=n.nodeType===1&&n.classList.contains('g');var txt=n.textContent;var f=document.createDocumentFragment();
  txt.split(/(\s+)/).forEach(function(w){if(!w)return;if(/^\s+$/.test(w)){f.appendChild(document.createTextNode(w));return}
   var s=document.createElement('span');s.className='w'+(g?' g':'');s.textContent=w;ws.push(s);f.appendChild(s)});st.replaceChild(f,n)});
 function paint(){var r=st.getBoundingClientRect(),vh=innerHeight;var p=(vh*.85-r.top)/(r.height+vh*.35);p=Math.max(0,Math.min(1,p));
  var n=Math.round(p*ws.length);for(var i=0;i<ws.length;i++)ws[i].classList.toggle('on',i<n)}
 addEventListener('scroll',paint,{passive:true});addEventListener('resize',paint);paint()}

/* scroll reveal (with a gentle stagger inside grids) */
var targets=document.querySelectorAll('main > *:not(h1):not(.hero):not(.statement):not(.banner):not(script), .hero .stats, main section > *, .grid > .tile, .cards > .card, .foot .slip');
targets.forEach(function(el){el.setAttribute('data-reveal','')});
document.querySelectorAll('.grid,.cards').forEach(function(g){Array.prototype.forEach.call(g.children,function(c,i){c.style.setProperty('--d',(i*0.07)+'s')})});
if('IntersectionObserver' in window&&!reduce){
 var io=new IntersectionObserver(function(es){es.forEach(function(x){if(x.isIntersecting){x.target.classList.add('in');io.unobserve(x.target);
  x.target.querySelectorAll&&x.target.querySelectorAll('.v').forEach(count);if(x.target.classList.contains('tile'))count(x.target.querySelector('.v'))}})},{rootMargin:'0px 0px -6% 0px'});
 targets.forEach(function(el){io.observe(el)});
}else{targets.forEach(function(el){el.classList.add('in')})}

/* numbers count up once, then show the exact original text */
function count(v){if(!v||reduce||v.dataset.counted)return;v.dataset.counted='1';var txt=v.textContent.trim();
 var m=txt.match(/^([+\-]?)(\$?)([\d,]+(?:\.\d+)?)(%?)$/);if(!m)return;var target=parseFloat(m[3].replace(/,/g,''));if(!isFinite(target)||target===0)return;
 var dec=(m[3].split('.')[1]||'').length,t0=performance.now(),dur=1100;
 (function f(t){var p=Math.min(1,(t-t0)/dur),e=1-Math.pow(1-p,4),n=target*e;
  v.textContent=m[1]+m[2]+n.toLocaleString('en-US',{minimumFractionDigits:dec,maximumFractionDigits:dec})+m[4];
  if(p<1)requestAnimationFrame(f);else v.textContent=txt})(t0)}

/* chart line draws itself */
document.querySelectorAll('.chart .port').forEach(function(p){if(reduce||!p.getTotalLength)return;var L=p.getTotalLength();
 p.style.strokeDasharray=L;p.style.strokeDashoffset=L;p.getBoundingClientRect();p.style.transition='stroke-dashoffset 1.6s cubic-bezier(.16,1,.3,1) .3s';p.style.strokeDashoffset=0});

/* chart hover: nearest point -> crosshair + tooltip (time in IST and ET, equity, returns) */
document.querySelectorAll('.cwrap').forEach(function(wr){var pts;try{pts=JSON.parse(wr.dataset.pts)}catch(e){return}
 var svg=wr.querySelector('svg'),hit=svg.querySelector('.hit'),g=svg.querySelector('.hov'),hl=g.querySelector('.hl'),hd=g.querySelector('.hd'),hs=g.querySelector('.hs'),tip=wr.querySelector('.ctip'),W=+wr.dataset.w;
 function tz(d,z){return d.toLocaleString('en-GB',{timeZone:z,day:'numeric',month:'short',hour:'2-digit',minute:'2-digit',hour12:false})}
 function pc(v){return v==null?'-':(v>=0?'+':'')+(v*100).toFixed(2)+'%'}
 function cl(v){return v==null?'':(v>=0?'up':'dn')}
 function show(ev){var r=svg.getBoundingClientRect(),cx=((ev.touches?ev.touches[0].clientX:ev.clientX)-r.left)*W/r.width,b=0,bd=1e9;
  for(var k=0;k<pts.length;k++){var d=Math.abs(pts[k].x-cx);if(d<bd){bd=d;b=k}}var p=pts[b];
  g.style.display='';hl.setAttribute('x1',p.x);hl.setAttribute('x2',p.x);hd.setAttribute('cx',p.x);hd.setAttribute('cy',p.y);
  if(p.y2!=null){hs.style.display='';hs.setAttribute('cx',p.x);hs.setAttribute('cy',p.y2)}else hs.style.display='none';
  var d=new Date(p.t),gap=(p.s==null)?null:p.p-p.s;
  tip.innerHTML='<div class="t">'+tz(d,'Asia/Kolkata')+' IST &middot; '+tz(d,'America/New_York')+' ET</div>'+
   (p.e!=null?'<div>Fund value <b>$'+p.e.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2})+'</b></div>':'')+
   '<div>Fund return <b class="'+cl(p.p)+'">'+pc(p.p)+'</b></div>'+
   (p.s!=null?'<div>S&amp;P 500 (SPY) <b class="'+cl(p.s)+'">'+pc(p.s)+'</b></div><div>Fund vs market <b class="'+cl(gap)+'">'+(gap>=0?'ahead ':'behind ')+Math.abs(gap*100).toFixed(2)+' pts</b></div>':'');
  tip.classList.add('on');var px=p.x*r.width/W,tw=tip.offsetWidth,left=px+14;if(left+tw>r.width)left=px-tw-14;if(left<0)left=0;
  tip.style.left=left+'px';tip.style.top=Math.max(0,p.y*r.height/(+svg.viewBox.baseVal.height)-tip.offsetHeight-10)+'px'}
 function hide(){g.style.display='none';tip.classList.remove('on')}
 hit.addEventListener('mousemove',show);hit.addEventListener('touchstart',show,{passive:true});hit.addEventListener('touchmove',show,{passive:true});
 hit.addEventListener('mouseleave',hide);hit.addEventListener('touchend',function(){setTimeout(hide,1800)})});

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
 if(r.top<90||r.bottom>innerHeight-40)el.scrollIntoView({block:r.height>innerHeight*.6?'start':'center',behavior:reduce?'auto':'smooth'});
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
 card.innerHTML='<div class="eyebrow"></div><div class="tour-bar"><i></i></div><p aria-live="polite"></p><div class="row"><button class="tour-x" type="button" data-k="end">Skip</button><span class="sp"></span><button class="btn ghost sm" type="button" data-k="back">Back</button><button class="btn sm" type="button" data-k="next">Next</button></div>';
 document.body.appendChild(spot);document.body.appendChild(card);
 card.addEventListener('click',function(e){var k=e.target.getAttribute('data-k');if(k==='next'){i<steps.length-1?show(i+1):end()}else if(k==='back'&&i>0){show(i-1)}else if(k==='end'){end()}});
 show(0)}
function end(){open=false;if(spot)spot.remove();if(card)card.remove();if(btn)btn.focus({preventScroll:true})}
if(btn)btn.addEventListener('click',function(){open?end():start()});
addEventListener('keydown',function(e){if(!open)return;if(e.key==='Escape')end();else if(e.key==='ArrowRight'&&i<steps.length-1)show(i+1);else if(e.key==='ArrowLeft'&&i>0)show(i-1)});
addEventListener('resize',place);addEventListener('scroll',place,{passive:true});
})();
/* faster tab switches: Chrome/Edge prerender a page on hover (speculation rules in the page);
   other browsers get a prefetch on hover or touch, so the click is served from cache */
(function(){
if(window.HTMLScriptElement&&HTMLScriptElement.supports&&HTMLScriptElement.supports('speculationrules'))return;
var done={};
function pre(a){var h=a.getAttribute('href');if(!h||h.charAt(0)!=='/'||done[h]||h===location.pathname)return;
done[h]=1;var l=document.createElement('link');l.rel='prefetch';l.href=h;document.head.appendChild(l)}
document.addEventListener('mouseover',function(e){var a=e.target.closest&&e.target.closest('a[href^="/"]');if(a)pre(a)},{passive:true});
document.addEventListener('touchstart',function(e){var a=e.target.closest&&e.target.closest('a[href^="/"]');if(a)pre(a)},{passive:true});
})();
"""
