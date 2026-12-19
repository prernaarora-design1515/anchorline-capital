"""Jinja templates kept in Python (no package-data issues on Vercel). Server-rendered; the small inline
script (web/assets.py) only adds motion, the light/dark switch and the guided tour, so every page still
works with JavaScript off. Inline SVG for the one chart: small and fast on a phone."""

from anchorline.web.assets import CSS, JS, THEME_BOOT

REPO_URL = "https://github.com/prernaarora-design1515/anchorline-capital"
SUBMITTED_BY = "Prerna Arora"

BASE = """<!doctype html><html lang="en" data-theme="dark"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }} - Anchorline Capital</title>
<meta name="color-scheme" content="dark light">
<script>{% raw %}""" + THEME_BOOT + """{% endraw %}</script>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600&display=swap">
<style>{% raw %}""" + CSS + """{% endraw %}</style></head><body>
<a class="skip" href="#main">Skip to content</a>
{% if ticker %}<div class="ticker" role="region" aria-label="Live ticker" data-tour="A live strip: whether the US market is open and when it next opens or closes (IST), the portfolio, today's change, cash, each open position's move since entry and its sell-by date, progress to 20 trades, the next daily report and the latest news read. Hover to pause.">
<span class="live"><span class="dot" aria-hidden="true"></span>Live</span>
<div class="rail"><div class="track"><ul>{% for x in ticker %}<li><b>{{ x.k }}</b>{% if x.href %}<a href="{{ x.href }}" rel="noopener noreferrer" target="_blank">{{ x.v }}</a>{% else %}<span class="{{ x.cls }}">{{ x.v }}</span>{% endif %}</li>{% endfor %}</ul></div></div>
</div>{% endif %}
<header class="top">
<a class="brand" href="/" aria-label="Anchorline Capital home"><span class="mark" aria-hidden="true"></span><span>Anchorline <span class="g">Capital</span></span></a>
<nav class="nav" aria-label="Views" data-tour="Switch views here: Home, Operator (every detail), Family (one family's share), Founder (one screen) and Evaluate (a checklist for the assessor).">
<a href="/">Home</a><a href="/operator">Operator</a><a href="/family">Family</a><a href="/founder">Founder</a><a href="/evaluate">Evaluate</a></nav>
<div class="actions">
<button class="btn sm" id="tour-btn" type="button" aria-label="Take a guided tour of this page">Tour<span class="long"> this page</span></button>
<button class="icon" id="theme-btn" type="button" aria-label="Switch light or dark mode" data-tour="Light or dark mode. Your choice is remembered on this device.">
<svg class="moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg>
<svg class="sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
</button></div>
</header>
<main id="main">
<p class="banner" data-tour="Everything here is simulated money on an Alpaca paper account, read live from the pilot's database. This line shows when the account was last read from Alpaca and when the worker last ran."><span class="dot" aria-hidden="true"></span><span>Paper-trading learning exercise with simulated money. Not investment advice.
{% if updated %}Account snapshot {{ updated|when }}.{% endif %}{% if health and health.last_tick_at %} Worker last ran {{ health.last_tick_at|when_short }}.{% endif %}</span></p>
{% if health and health.stale_alert %}<p class="alert" role="alert"><strong>No worker tick for {{ health.stale_minutes }} min during US market hours.</strong>
Numbers below may be out of date. Open positions keep their protective stop orders at the broker.</p>{% endif %}
{% block body %}{% endblock %}
</main>
<footer class="foot"><div class="in">
<div class="slip" data-tour="The assignment submission: who submitted it, when, the assessment window and where the source code is.">
<div><p class="eyebrow">Assignment submission</p>
<h3>Anchorline Capital: a news-driven <span class="g">paper-trading</span> pilot</h3>
<p class="mut">An unattended system that reads public US market news and filings, trades a simulated $100,000 account,
emails a daily report and explains every trade.</p>
{% if submission and submission.submitted %}<span class="stamp">&#10003; Submitted for assessment</span>{% else %}<span class="stamp ready">Ready for assessment</span>{% endif %}</div>
<dl class="facts">
{% if submission and submission.submitted %}<div><dt>Submitted by</dt><dd>""" + SUBMITTED_BY + """</dd></div>
<div><dt>Submitted on</dt><dd>{{ submission.on }} (IST)</dd></div>
{% else %}<div><dt>Prepared by</dt><dd>""" + SUBMITTED_BY + """</dd></div>
<div><dt>Submission</dt><dd>Due 16 December 2026 (IST)</dd></div>
{% endif %}<div><dt>Assessment window</dt><dd>14 to 18 December 2026, trading extended to 23 December<br><span class="mut">US market hours, 20:00 to 02:30 IST</span></dd></div>
<div><dt>Account</dt><dd>Alpaca paper trading, $100,000 simulated</dd></div>
<div><dt>Source code</dt><dd><a href=\"""" + REPO_URL + """\" rel="noopener noreferrer" target="_blank">GitHub repository &#8599;</a></dd></div>
<div><dt>Live dashboard</dt><dd>This site, read-only, no login</dd></div>
</dl></div>
<div class="fine"><span>Read-only view of the pilot's database. Times shown in IST and US Eastern.</span><span>Simulated money only. Not investment advice.</span></div>
</div></footer>
<script>{% raw %}""" + JS + """{% endraw %}</script>
<script type="speculationrules">{"prerender":[{"where":{"href_matches":"/*"},"eagerness":"moderate"}]}</script>
</body></html>"""

INDEX = """{% extends "base" %}{% block body %}
<section class="hero">
<div class="orb" aria-hidden="true"><svg viewBox="0 0 200 200"><defs>
<linearGradient id="gl" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#e9fff0" stop-opacity=".95"/><stop offset=".45" stop-color="#7fe0a6" stop-opacity=".75"/><stop offset="1" stop-color="#2c7f86" stop-opacity=".55"/></linearGradient>
<linearGradient id="gl2" x1="1" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffffff" stop-opacity=".7"/><stop offset="1" stop-color="#ffffff" stop-opacity="0"/></linearGradient></defs>
<g class="float"><path d="M100 8c6 52 40 86 92 92-52 6-86 40-92 92-6-52-40-86-92-92 52-6 86-40 92-92z" fill="url(#gl)"/>
<path d="M100 8c6 52 40 86 92 92-52 6-86 40-92 92-6-52-40-86-92-92 52-6 86-40 92-92z" fill="none" stroke="url(#gl2)" stroke-width="1.5"/>
<path d="M100 62c3 20 18 35 38 38-20 3-35 18-38 38-3-20-18-35-38-38 20-3 35-18 38-38z" fill="#000" fill-opacity=".55"/></g></svg></div>
<p class="eyebrow">Paper-trading pilot &middot; 14 to 23 December 2026</p>
<h1>Trades only on news it can <span class="g">prove</span>.</h1>
<p class="lead">A $100,000 simulated account that buys on specific, linkable news and sells within three trading days.</p>
<div class="cta"><a class="btn" href="/evaluate" data-tour="Assessing this assignment? Start here: every requirement with its live status and evidence."><span data-roll>Evaluate the pilot</span><span class="arr" aria-hidden="true">&#8599;</span></a>
<a class="btn ghost" href="/operator">See every trade and its reason</a></div>
<div class="stats" data-tour="The key numbers: portfolio value, return since the start, completed trades against the target of 20, and whether the system is healthy.">
<div class="stat"><div class="v">{{ (acct.equity if acct.available else acct.starting_equity)|money }}</div><div class="k">portfolio value{% if not acct.available %} (starts 14 Dec){% endif %}</div></div>
{% if acct.available %}<div class="stat"><div class="v {{ acct.return_pct|cls }}">{{ acct.return_pct|pct }}</div>{% else %}<div class="stat"><div class="v">0.00%</div>{% endif %}<div class="k">return since start</div></div>
<div class="stat"><div class="v">{{ n_done }}</div><div class="k">trades completed, target 20</div></div>
<div class="stat"><div class="v {{ 'ok' if health.healthy else 'bad' }}">{{ 'Healthy' if health.healthy else ('Offline' if not health.worker_ok else 'Check') }}</div><div class="k">system, last heartbeat {{ health.heartbeat_at|when_short }}</div></div>
</div>
</section>
<p class="statement">An AI model reads the news and proposes. <span class="g">Fixed rules in code</span> approve, resize or reject every order, and every position is sold within three trading days.</p>
<div class="cards" data-tour="Pick a view. Each one is written for a different reader.">
<a class="card" href="/operator"><span class="no">01</span><span class="go" aria-hidden="true">&#8599;</span><b>Operator</b><span>Every trade with its news and reason, ideas not taken, positions, source trust, email log, health and cost.</span></a>
<a class="card" href="/family"><span class="no">02</span><span class="go" aria-hidden="true">&#8599;</span><b>Family</b><span>One family's share of the fund in plain language: value, return, holdings and recent activity.</span></a>
<a class="card" href="/founder"><span class="no">03</span><span class="go" aria-hidden="true">&#8599;</span><b>Founder</b><span>One screen: value, return, today's change, open positions, trades completed and system health.</span></a>
</div>
{% endblock %}"""

TILES = """<div class="grid" data-tour="The key numbers: portfolio value, return since the start, today's change, cash, open positions, completed trades (target 20) and whether the trading system is healthy.">
{% if acct.available %}
<div class="tile"><div class="k">Portfolio value</div><div class="v">{{ acct.equity|money }}</div></div>
<div class="tile"><div class="k">Return since start</div><div class="v {{ acct.return_pct|cls }}">{{ acct.return_pct|pct }}</div>
<div class="k">{{ acct.return_abs|money_signed }}</div></div>
<div class="tile"><div class="k">Today</div><div class="v {{ acct.today_pct|cls }}">{{ acct.today_pct|pct }}</div>
<div class="k">{{ acct.today_abs|money_signed }}</div></div>
<div class="tile"><div class="k">Cash</div><div class="v">{{ acct.cash|money }}</div></div>
{% else %}
<div class="tile"><div class="k">Portfolio value</div><div class="v">{{ acct.starting_equity|money }}</div>
<div class="k">No account snapshot yet (the pilot starts 14 Dec)</div></div>
{% endif %}
<div class="tile"><div class="k">Open positions</div><div class="v">{{ n_open }}</div></div>
<div class="tile"><div class="k">Trades completed</div><div class="v">{{ n_done }}</div><div class="k">target 20</div></div>
<div class="tile"><div class="k">System</div><div class="v {{ 'ok' if health.healthy else 'bad' }}">
{{ 'Healthy' if health.healthy else ('Worker offline' if not health.worker_ok else 'Needs attention') }}</div>
<div class="k">last heartbeat {{ health.heartbeat_at|when_short }}</div></div>
</div>"""

SUMMARY = """{% extends "base" %}{% block body %}
<p class="eyebrow">Founder</p>
<h1>The fund on one screen</h1>
{% if today %}<p class="lead" data-tour="What the system did today, in one line: news read, ideas checked, buys and sells, and why nothing was bought on a quiet day.">
<strong>Today ({{ today.day }}, US Eastern):</strong> read {{ today.news }} news item(s), checked {{ today.ideas }} trade idea(s),
bought {{ today.bought }}, sold {{ today.sold }}.{% if today.why %} {{ today.why }}{% endif %}</p>{% endif %}
{% include "tiles" %}
{% if acct.available %}<p class="mut">Values as of {{ acct.as_of|when }}. Starting value {{ acct.starting_equity|money }}.</p>{% endif %}
<section data-tour="What the fund holds right now, and the date by which each position must be sold (at most 3 trading days).">
<h2>Open positions</h2>
{% if open %}<div class="tw"><table><tr><th>Stock</th><th>Value</th><th>Sell by</th></tr>
{% for p in open %}<tr><td>{{ p.ticker }}</td><td class="n">{{ p.market_value|money }}</td><td>{{ p.deadline or '-' }}</td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">No open positions.</p>{% endif %}
</section>
{% endblock %}"""

FAMILY = """{% extends "base" %}{% block body %}
<p class="eyebrow">Family</p>
<h1>Your family's share</h1>
<p class="lead">This view assumes the fund is split into {{ share.den }} equal family shares; it shows
{{ share.num }} of {{ share.den }} ({{ share.frac|pct_plain }}) of the whole portfolio. Other families' details are not shown.</p>
<div class="grid" data-tour="Your family's part of the fund: what it is worth now, what it started at, the gain or loss so far and today's change.">
<div class="tile"><div class="k">Value of your share</div><div class="v">{{ fam.value|money }}</div></div>
<div class="tile"><div class="k">Started at</div><div class="v">{{ fam.start|money }}</div></div>
<div class="tile"><div class="k">Gain or loss so far</div><div class="v {{ fam.ret|cls }}">{{ fam.abs|money_signed }}</div>
<div class="k">{{ fam.ret|pct }}</div></div>
<div class="tile"><div class="k">Today</div><div class="v {{ fam.today_pct|cls }}">{{ fam.today|money_signed }}</div></div>
</div>
<section data-tour="What your share is invested in right now. Anything not invested stays in cash.">
<h2>What your share holds</h2>
{% if fam.holdings %}<div class="tw"><table><tr><th>Holding</th><th>Your part</th><th>Share of your money</th></tr>
{% for h in fam.holdings %}<tr><td>{{ h.name }}</td><td class="n">{{ h.value|money }}</td><td class="n">{{ h.weight|pct_plain }}</td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">Nothing yet: your share is all in cash.</p>{% endif %}
</section>
<section data-tour="The latest buys and sells, each with the reason in plain words.">
<h2>Recently</h2>
{% if activity %}<ul>{% for a in activity %}<li>{{ a.at|when_short }}: <b>{{ a.what }}</b>{% if a.why %} ({{ a.why }}){% endif %}</li>{% endfor %}</ul>
{% else %}<p class="empty">No trades yet. The pilot trades from 14 to 23 December 2026; every position is sold within 3 trading days.</p>{% endif %}
</section>
<p class="mut">The fund buys a stock only after specific news about it, keeps any one stock to at most 10% of the
fund, always keeps at least 10% in cash, and sells everything by the close on 23 December.</p>
{% endblock %}"""

OPERATOR = """{% extends "base" %}{% block body %}
<p class="eyebrow">Operator</p>
<h1>Every trade, and why</h1>
{% include "tiles" %}
<section data-tour="The portfolio's return since the start (solid line) against the S&amp;P 500 ETF, SPY, over the same time (dashed).">
<h2>Equity versus SPY</h2>
{% if chart %}{% if cs %}<div class="csum">
<div><span class="mut">Fund since start</span><b class="{{ 'up' if cs.port >= 0 else 'dn' }}">{{ '%+.2f'|format(cs.port*100) }}%</b></div>
{% if cs.spy is not none %}<div><span class="mut">S&amp;P 500 (SPY) same time</span><b class="{{ 'up' if cs.spy >= 0 else 'dn' }}">{{ '%+.2f'|format(cs.spy*100) }}%</b></div>
<div><span class="mut">Fund vs market</span><b class="{{ 'up' if cs.gap >= 0 else 'dn' }}">{{ 'Ahead' if cs.gap >= 0 else 'Behind' }} by {{ '%.2f'|format((cs.gap*100)|abs) }} pts</b></div>{% endif %}
<div><span class="mut">Best / worst point</span><b>{{ '%+.2f'|format(cs.hi*100) }}% / {{ '%+.2f'|format(cs.lo*100) }}%</b></div>
</div>{% endif %}
<div class="tw chartbox"><div class="legend"><span><i class="lg-port"></i>Fund</span>{% if has_spy %}<span><i class="lg-spy"></i>S&amp;P 500 (SPY)</span>{% endif %}<span class="mut hint">Hover or tap the chart to see the value at any moment</span></div>{{ chart|safe }}</div>
<p class="mut">How to read it: both lines start at 0% on the first day. Above 0% means money made, below means money lost. When the green line is above the dashed one, the fund is beating simply holding the S&amp;P 500{% if not has_spy %} (no SPY data recorded yet){% endif %}.</p>
{% else %}<p class="empty">Not enough snapshots yet to draw a curve.</p>{% endif %}
</section>

<section data-tour="Every trade: the news that caused it (the headline links to the source), the thesis, the planned exit, prices, and profit or loss compared with SPY.">
<h2>Trades ({{ trades|length }})</h2>
{% if trades %}<div class="tw"><table><tr><th>Stock</th><th>Why (news and thesis)</th><th>Entry</th><th>Exit</th><th>P&amp;L</th></tr>
{% for t in trades %}<tr><td><b>{{ t.ticker }}</b><br><span class="mut">{{ t.status }}</span></td>
<td><a href="{{ t.url }}" rel="noopener noreferrer" target="_blank">{{ t.headline }}</a><br><span class="mut">{{ t.source }}, {{ t.published_at|when_short }}</span><br>{{ t.thesis }}
<br><span class="mut">Planned exit {{ t.planned_exit or '-' }}, deadline {{ t.deadline or '-' }}; stop {{ t.stop|money }}, target {{ t.target|money }}</span></td>
<td class="n">{{ t.qty|num }} @ {{ t.entry_price|money }}<br><span class="mut">{{ t.entered_at|when_short }}</span>
<br><span class="mut mono" title="Alpaca client order IDs">{{ t.entry_order }}{% for o in t.orders %}{% if o != t.entry_order %}<br>{{ o }}{% endif %}{% endfor %}</span></td>
<td class="n">{{ t.exit_price|money }}<br><span class="mut">{{ t.exited_at|when_short }}{% if t.exit_reason %}<br>{{ t.exit_reason }}{% endif %}</span></td>
<td class="n {{ t.pnl|cls }}">{{ t.pnl|money_signed }}<br>{{ t.return_pct|pct }}{% if t.spy_return_pct is not none %}<br><span class="mut">SPY {{ t.spy_return_pct|pct }}</span>{% endif %}</td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">No trades yet.</p>{% endif %}
</section>

<section data-tour="Positions open right now, with the date each one must be sold by.">
<h2>Open positions</h2>
{% if open %}<div class="tw"><table><tr><th>Stock</th><th>Qty</th><th>Entry</th><th>Value</th><th>Sell by</th><th>Status</th></tr>
{% for p in open %}<tr><td>{{ p.ticker }}</td><td class="n">{{ p.qty|num }}</td><td class="n">{{ p.entry_price|money }}</td><td class="n">{{ p.market_value|money }}</td><td>{{ p.deadline or '-' }}</td><td>{{ p.status }}</td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">No open positions.</p>{% endif %}
</section>

<section data-tour="News the system looked at but did not trade, and the exact reason each idea was rejected.">
<h2>Ideas not taken (latest {{ ideas|length }})</h2>
{% if ideas %}<div class="tw"><table><tr><th>When</th><th>Stock</th><th>Stage</th><th>Score</th><th>Why not</th></tr>
{% for d in ideas %}<tr><td>{{ d.at|when_short }}</td><td>{{ d.ticker or '-' }}</td><td>{{ d.stage }} / {{ d.status }}</td><td class="n">{{ d.score|num }}</td>
<td>{% if d.url %}<a href="{{ d.url }}" rel="noopener noreferrer" target="_blank">{{ d.headline }}</a><br>{% endif %}<span class="mut">{{ d.reason }}</span></td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">None recorded yet.</p>{% endif %}
</section>

<section data-tour="How much the system trusts each news source. It learns from every closed trade: sources whose news led to good trades gain trust.">
<h2>Source trust</h2>
<div class="tw"><table><tr><th>Source</th><th>Start</th><th>Now</th><th>Feed health</th></tr>
{% for x in sources %}<tr><td>{{ x.name }}</td><td class="n">{{ '%.3f'|format(x.prior) }}</td><td class="n">{{ '%.3f'|format(x.trust) }}</td>
<td class="mut">{% if x.last_error_at and (not x.last_ok or x.last_error_at > x.last_ok) %}<span class="bad">failing</span>{% elif x.last_ok %}ok {{ x.last_ok|when_short }}{% else %}not fetched yet{% endif %}</td></tr>{% endfor %}
</table></div>
{% if trust %}<h2>Trust changes (each caused by one closed trade)</h2><div class="tw"><table><tr><th>When</th><th>Source</th><th>Trade</th><th>vs SPY</th><th>Trust</th></tr>
{% for u in trust %}<tr><td>{{ u.at|when_short }}</td><td>{{ u.source }}</td><td>{{ u.ticker }} ({{ u.event_type or '-' }})</td><td class="n">{{ u.excess|pct }}</td><td class="n">{{ '%.3f'|format(u.before) }} &rarr; {{ '%.3f'|format(u.after) }}</td></tr>{% endfor %}
</table></div>{% endif %}
{% if events %}<h2>Outcomes by event type</h2><div class="tw"><table><tr><th>Event</th><th>Trades</th><th>Right / wrong vs SPY</th><th>Avg return</th><th>Avg vs SPY</th></tr>
{% for g in events %}<tr><td>{{ g.event_type }}</td><td class="n">{{ g.trades }}</td><td class="n">{{ g.right }} / {{ g.wrong }}</td><td class="n">{{ g.avg_return|pct }}</td><td class="n">{{ g.avg_excess|pct }}</td></tr>{% endfor %}
</table></div>{% endif %}
</section>

<section data-tour="Every change to the trading rules, including changes sent by authenticated email from the squad address.">
<h2>Policy changes</h2>
<div class="tw"><table><tr><th>Version</th><th>From</th><th>By</th><th>Changed</th></tr>
{% for v in policies %}<tr><td>{{ v.version }}</td><td>{{ v.at|when_short }}</td><td>{{ v.origin }}</td>
<td>{% if v.diff %}{% for k, ab in v.diff.items() %}{{ k }}: {{ ab[0] }} &rarr; {{ ab[1] }}<br>{% endfor %}{% else %}<span class="mut">{{ v.note or 'defaults' }}</span>{% endif %}</td></tr>{% endfor %}
</table></div>
</section>

<section data-tour="Instructions received by email and what the system did with each. Mail from anyone else is ignored and never answered.">
<h2>Email log</h2>
{% set outside = mails|selectattr('subject', 'none')|list %}{% set squad = mails|rejectattr('subject', 'none')|list %}
{% if outside %}<p class="mut">{{ outside|length }} email(s) from outside senders were ignored (never read for instructions, never answered); latest {{ outside[0].at|when_short }}.</p>{% endif %}
{% if squad %}<div class="tw"><table><tr><th>When</th><th>From</th><th>Subject</th><th>Result</th></tr>
{% for m in squad %}<tr><td>{{ m.at|when_short }}</td><td>{{ m.sender }}</td><td>{{ m.subject or '(not shown)' }}</td><td>{{ m.classification }}{% if m.outcome %}<br><span class="mut">{{ m.outcome }}</span>{% endif %}</td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">No email from the squad address yet.</p>{% endif %}
{% if sent %}<p class="mut">Sent by the system: {% for o in sent[:15] %}{{ o.kind }} "{{ o.subject }}" ({{ o.status }}, {{ o.at|when_short }}){% if not loop.last %}; {% endif %}{% endfor %}</p>{% endif %}
</section>

<section data-tour="Is the trading worker alive? Its last heartbeat, the jobs it ran in the last 24 hours, and any recent errors.">
<h2>System health</h2>
<ul><li>Worker: <span class="{{ 'ok' if health.worker_ok else 'bad' }}">{{ 'running' if health.worker_ok else 'offline or stale' }}</span>,
last heartbeat {{ health.heartbeat_at|when }}{% if health.phase %}, phase {{ health.phase }}{% endif %}{% if health.dry_run %} (dry run){% endif %}</li>
<li>Jobs in the last 24 h: {% for j, st in health.jobs_24h.items() %}{{ j }} {% for k, n in st.items() %}{{ n }} {{ k }}{% if not loop.last %}/{% endif %}{% endfor %}{% if not loop.last %}; {% endif %}{% else %}none{% endfor %}</li>
<li>Failing news sources: {{ health.failing_sources|join(', ') or 'none' }}</li>
{% for e in health.recent_errors %}<li class="mut">{{ e.at|when_short }} {{ e.job }}: {{ e.error }}</li>{% endfor %}</ul>
</section>

<section data-tour="What the AI calls would cost on a paid plan, and what was actually spent: $0, because everything runs on free tiers.">
<h2>Cost per day</h2>
{% if quota %}<p>Model calls today (free tier, the day resets at midnight Pacific): <strong>{{ quota.total }}</strong>{% if quota.calls %}
({% for k, n in quota.calls.items() %}{{ k }} {{ n }}{% if not loop.last %}, {% endif %}{% endfor %}){% endif %}.
{% if quota.limited %}<span class="bad">Free-tier limit reached today: new entries are paused until it resets; exits and stops keep working.</span>
{% elif quota.blocks %}<span class="mut">Short rate-limit pauses today: {% for k, n in quota.blocks.items() %}{{ k }} {{ n }}{% if not loop.last %}, {% endif %}{% endfor %}.</span>
{% else %}<span class="ok">Within the free-tier limits.</span>{% endif %}</p>{% endif %}
{% if costs %}<div class="tw"><table><tr><th>Day (UTC)</th><th>Model calls</th><th>Tokens in / out</th><th>Paid-tier equivalent</th><th>Actual spend</th></tr>
{% for c in costs %}<tr><td>{{ c.day }}</td><td class="n">{{ c.calls }}</td><td class="n">{{ c.input_tokens }} / {{ c.output_tokens }}</td><td class="n">{{ c.paid_equivalent_usd|money }}</td><td class="n">{{ (c.actual_usd + c.hosting_usd)|money }}</td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">No model calls yet.</p>{% endif %}
<p class="mut">Actual spend is $0: Gemini free tier (no billing), Neon free plan, Vercel Hobby, worker ticks on GitHub Actions (free on a public repository) with the student's PC as backup.</p>
</section>
{% endblock %}"""

EVALUATE = """{% extends "base" %}{% block body %}
<p class="eyebrow">For the assessor</p>
<h1>How to evaluate this pilot</h1>
<p class="lead">Anchorline Capital reads public US market news and SEC filings, buys a stock only when a specific
news event supports it, sells within 3 trading days, and runs by itself on an Alpaca paper account
($100,000 simulated) from 14 to 18 December 2026, extended to 23 December. An AI model only proposes; fixed rules in code approve, resize or reject every order.</p>
<section data-tour="Each requirement from the brief, its live status, and where the evidence is.">
<h2>Requirements checklist</h2>
<div class="tw"><table><tr><th>Requirement</th><th>Status</th><th>Evidence</th></tr>
{% for r in checks %}<tr><td>{{ r.req }}</td><td><b>{{ r.status }}</b></td><td>{{ r.evidence }} <a href="{{ r.href }}">Open &#8594;</a></td></tr>{% endfor %}
</table></div>
</section>
<section data-tour="Where each kind of evidence lives.">
<h2>Where to find things</h2>
<ul>
<li><b>Trades and their news links:</b> <a href="/operator">Operator</a>, Trades. Each row has the headline (clickable), source, publish time, thesis, planned exit, entry and exit, and P&amp;L.</li>
<li><b>Ideas the system rejected, and why:</b> Operator page, Ideas not taken.</li>
<li><b>Daily emails:</b> sent to the squad address about 19:00 IST each trading day (before the US open); listed in the Operator page, Email log.</li>
<li><b>Condition changes by email:</b> Operator page, Policy versions (each with its origin and time) and Email log.</li>
<li><b>Source trust learning:</b> Operator page, Source trust and Trust changes.</li>
<li><b>System health:</b> <a href="/health">/health</a> (last worker run, market open or closed).</li>
<li><b>Source code and full write-up:</b> the GitHub repository linked below (EVALUATION.md).</li>
</ul>
</section>
<section data-tour="How to check any trade against the Alpaca paper account yourself.">
<h2>Verify a trade against Alpaca</h2>
<ol>
<li>Every order this system sends has a client order ID starting with <code>al-</code>:
<code>al-d&lt;decision&gt;-entry</code> for a buy (with its broker-side stop and target),
<code>al-t&lt;trade&gt;-exit-&lt;n&gt;</code>, <code>-protect-</code> or <code>-trim-</code> for sells.</li>
<li>In the Alpaca paper dashboard, open Orders and match the client order ID shown under each trade's entry in the Operator page.</li>
<li>Times here are shown in IST and US Eastern; Alpaca shows US Eastern. Fill price and quantity should match to the cent and share.</li>
<li>The news link and its publish time come before the buy time for every trade.</li>
</ol>
</section>
{% endblock %}"""

TEMPLATES = {"base": BASE, "index": INDEX, "tiles": TILES, "summary": SUMMARY, "family": FAMILY, "operator": OPERATOR, "evaluate": EVALUATE}
