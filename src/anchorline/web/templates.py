"""Jinja templates kept in Python (no package-data issues on Vercel). Server-rendered, no JavaScript,
inline SVG for the one chart: small and fast on a phone."""

BASE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }} - Anchorline Capital</title>
<style>
:root{--fg:#1d2433;--mut:#5b6475;--line:#e3e6ec;--bg:#fff;--card:#f7f8fa;--up:#0a7d3c;--dn:#b42318;--acc:#2448b8}
@media (prefers-color-scheme:dark){:root{--fg:#e8ebf1;--mut:#a3abba;--line:#2c3240;--bg:#12151c;--card:#1a1e27;--up:#4cc38a;--dn:#ff7b72;--acc:#8fb0ff}}
*{box-sizing:border-box}body{font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--fg);background:var(--bg);margin:0}
main{max-width:72rem;margin:0 auto;padding:1rem}
header{border-bottom:1px solid var(--line);padding:.6rem 1rem;display:flex;flex-wrap:wrap;gap:.4rem 1rem;align-items:baseline}
header a{color:var(--acc);text-decoration:none}header strong{margin-right:auto}
.banner{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:.5rem .8rem;color:var(--mut);font-size:.9rem}
h1{font-size:1.5rem;margin:.8rem 0 .2rem}h2{font-size:1.1rem;margin:1.6rem 0 .5rem}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(10rem,1fr));gap:.6rem}
.tile{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:.6rem .8rem}
.tile .k{color:var(--mut);font-size:.8rem}.tile .v{font-size:1.35rem;font-weight:600}
.up{color:var(--up)}.dn{color:var(--dn)}.mut{color:var(--mut)}
.tw{overflow-x:auto;border:1px solid var(--line);border-radius:8px}
table{border-collapse:collapse;width:100%;font-size:.88rem}th,td{padding:.4rem .55rem;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{background:var(--card);font-weight:600;white-space:nowrap}td.n{text-align:right;white-space:nowrap}
a{color:var(--acc)}.empty{color:var(--mut);padding:.6rem 0}
.chart{width:100%;height:auto;max-height:240px}.chart .port{fill:none;stroke:var(--acc);stroke-width:2}
.chart .spy{fill:none;stroke:var(--mut);stroke-width:1.5;stroke-dasharray:4 3}.chart .zero{stroke:var(--line)}.chart .ax{font-size:10px;fill:var(--mut)}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(15rem,1fr));gap:.8rem}
.card{display:block;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:1rem;text-decoration:none;color:var(--fg)}
.card b{color:var(--acc);font-size:1.1rem}.ok{color:var(--up);font-weight:600}.bad{color:var(--dn);font-weight:600}
footer{color:var(--mut);font-size:.8rem;margin:2rem 0 1rem}
</style></head><body>
<header><strong>Anchorline Capital</strong><a href="/">Home</a><a href="/operator">Operator (Karthik)</a>
<a href="/family">Family</a><a href="/summary">Summary (Mr Anand)</a></header>
<main>
<p class="banner">Paper-trading learning exercise with simulated money. Not investment advice.
Last updated {{ updated|when }}.</p>
{% block body %}{% endblock %}
<footer>Read-only view of the pilot's database. Times shown in IST and US Eastern.</footer>
</main></body></html>"""

INDEX = """{% extends "base" %}{% block body %}
<h1>Anchorline Capital pilot</h1>
<p>A news-driven trading pilot on a $100,000 paper (simulated) account, 14 to 18 December 2026.
Choose a view. No login needed; everything is read-only.</p>
<div class="cards">
<a class="card" href="/operator"><b>Operator view</b><br>For Karthik: every trade and its reason with news links,
ideas not taken, positions, equity versus SPY, source trust, policy changes, email log, health and cost.</a>
<a class="card" href="/family"><b>Family view</b><br>One family's share of the fund in plain language:
value, return, what it holds and what happened recently.</a>
<a class="card" href="/summary"><b>Summary</b><br>For Mr Anand: one screen with value, return, today's change,
positions, trades completed and whether the system is healthy.</a>
</div>
<h2>At a glance</h2>
{% include "tiles" %}
{% endblock %}"""

TILES = """<div class="grid">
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
<h1>Summary</h1>
{% include "tiles" %}
{% if acct.available %}<p class="mut">Values as of {{ acct.as_of|when }}. Starting value {{ acct.starting_equity|money }}.</p>{% endif %}
<h2>Open positions</h2>
{% if open %}<div class="tw"><table><tr><th>Stock</th><th>Value</th><th>Sell by</th></tr>
{% for p in open %}<tr><td>{{ p.ticker }}</td><td class="n">{{ p.market_value|money }}</td><td>{{ p.deadline or '-' }}</td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">No open positions.</p>{% endif %}
{% endblock %}"""

FAMILY = """{% extends "base" %}{% block body %}
<h1>Your family's share</h1>
<p>This view assumes the fund is split into {{ share.den }} equal family shares; it shows
{{ share.num }} of {{ share.den }} ({{ share.frac|pct_plain }}) of the whole portfolio. Other families' details are not shown.</p>
<div class="grid">
<div class="tile"><div class="k">Value of your share</div><div class="v">{{ fam.value|money }}</div></div>
<div class="tile"><div class="k">Started at</div><div class="v">{{ fam.start|money }}</div></div>
<div class="tile"><div class="k">Gain or loss so far</div><div class="v {{ fam.ret|cls }}">{{ fam.abs|money_signed }}</div>
<div class="k">{{ fam.ret|pct }}</div></div>
<div class="tile"><div class="k">Today</div><div class="v {{ fam.today_pct|cls }}">{{ fam.today|money_signed }}</div></div>
</div>
<h2>What your share holds</h2>
{% if fam.holdings %}<div class="tw"><table><tr><th>Holding</th><th>Your part</th><th>Share of your money</th></tr>
{% for h in fam.holdings %}<tr><td>{{ h.name }}</td><td class="n">{{ h.value|money }}</td><td class="n">{{ h.weight|pct_plain }}</td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">Nothing yet: your share is all in cash.</p>{% endif %}
<h2>Recently</h2>
{% if activity %}<ul>{% for a in activity %}<li>{{ a.at|when_short }}: <b>{{ a.what }}</b>{% if a.why %} ({{ a.why }}){% endif %}</li>{% endfor %}</ul>
{% else %}<p class="empty">No trades yet. The pilot trades from 14 to 18 December 2026; every position is sold within 3 trading days.</p>{% endif %}
<p class="mut">The fund buys a stock only after specific news about it, keeps any one stock to at most 10% of the
fund, always keeps at least 10% in cash, and sells everything by the close on 18 December.</p>
{% endblock %}"""

OPERATOR = """{% extends "base" %}{% block body %}
<h1>Operator view</h1>
{% include "tiles" %}
<h2>Equity versus SPY</h2>
{% if chart %}{{ chart|safe }}<p class="mut">Solid: portfolio return since start. Dashed: SPY over the same time{% if not has_spy %} (no SPY data recorded yet){% endif %}.</p>
{% else %}<p class="empty">Not enough snapshots yet to draw a curve.</p>{% endif %}

<h2>Trades ({{ trades|length }})</h2>
{% if trades %}<div class="tw"><table><tr><th>Stock</th><th>Why (news and thesis)</th><th>Entry</th><th>Exit</th><th>P&amp;L</th></tr>
{% for t in trades %}<tr><td><b>{{ t.ticker }}</b><br><span class="mut">{{ t.status }}</span></td>
<td><a href="{{ t.url }}" rel="noopener noreferrer" target="_blank">{{ t.headline }}</a><br><span class="mut">{{ t.source }}, {{ t.published_at|when_short }}</span><br>{{ t.thesis }}
<br><span class="mut">Planned exit {{ t.planned_exit or '-' }}, deadline {{ t.deadline or '-' }}; stop {{ t.stop|money }}, target {{ t.target|money }}</span></td>
<td class="n">{{ t.qty|num }} @ {{ t.entry_price|money }}<br><span class="mut">{{ t.entered_at|when_short }}</span></td>
<td class="n">{{ t.exit_price|money }}<br><span class="mut">{{ t.exited_at|when_short }}{% if t.exit_reason %}<br>{{ t.exit_reason }}{% endif %}</span></td>
<td class="n {{ t.pnl|cls }}">{{ t.pnl|money_signed }}<br>{{ t.return_pct|pct }}{% if t.spy_return_pct is not none %}<br><span class="mut">SPY {{ t.spy_return_pct|pct }}</span>{% endif %}</td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">No trades yet.</p>{% endif %}

<h2>Open positions</h2>
{% if open %}<div class="tw"><table><tr><th>Stock</th><th>Qty</th><th>Entry</th><th>Value</th><th>Sell by</th><th>Status</th></tr>
{% for p in open %}<tr><td>{{ p.ticker }}</td><td class="n">{{ p.qty|num }}</td><td class="n">{{ p.entry_price|money }}</td><td class="n">{{ p.market_value|money }}</td><td>{{ p.deadline or '-' }}</td><td>{{ p.status }}</td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">No open positions.</p>{% endif %}

<h2>Ideas not taken (latest {{ ideas|length }})</h2>
{% if ideas %}<div class="tw"><table><tr><th>When</th><th>Stock</th><th>Stage</th><th>Score</th><th>Why not</th></tr>
{% for d in ideas %}<tr><td>{{ d.at|when_short }}</td><td>{{ d.ticker or '-' }}</td><td>{{ d.stage }} / {{ d.status }}</td><td class="n">{{ d.score|num }}</td>
<td>{% if d.url %}<a href="{{ d.url }}" rel="noopener noreferrer" target="_blank">{{ d.headline }}</a><br>{% endif %}<span class="mut">{{ d.reason }}</span></td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">None recorded yet.</p>{% endif %}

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

<h2>Policy changes</h2>
<div class="tw"><table><tr><th>Version</th><th>From</th><th>By</th><th>Changed</th></tr>
{% for v in policies %}<tr><td>{{ v.version }}</td><td>{{ v.at|when_short }}</td><td>{{ v.origin }}</td>
<td>{% if v.diff %}{% for k, ab in v.diff.items() %}{{ k }}: {{ ab[0] }} &rarr; {{ ab[1] }}<br>{% endfor %}{% else %}<span class="mut">{{ v.note or 'defaults' }}</span>{% endif %}</td></tr>{% endfor %}
</table></div>

<h2>Email log</h2>
{% set outside = mails|selectattr('subject', 'none')|list %}{% set squad = mails|rejectattr('subject', 'none')|list %}
{% if outside %}<p class="mut">{{ outside|length }} email(s) from outside senders were ignored (never read for instructions, never answered); latest {{ outside[0].at|when_short }}.</p>{% endif %}
{% if squad %}<div class="tw"><table><tr><th>When</th><th>From</th><th>Subject</th><th>Result</th></tr>
{% for m in squad %}<tr><td>{{ m.at|when_short }}</td><td>{{ m.sender }}</td><td>{{ m.subject or '(not shown)' }}</td><td>{{ m.classification }}{% if m.outcome %}<br><span class="mut">{{ m.outcome }}</span>{% endif %}</td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">No email from the squad address yet.</p>{% endif %}
{% if sent %}<p class="mut">Sent by the system: {% for o in sent[:15] %}{{ o.kind }} "{{ o.subject }}" ({{ o.status }}, {{ o.at|when_short }}){% if not loop.last %}; {% endif %}{% endfor %}</p>{% endif %}

<h2>System health</h2>
<ul><li>Worker: <span class="{{ 'ok' if health.worker_ok else 'bad' }}">{{ 'running' if health.worker_ok else 'offline or stale' }}</span>,
last heartbeat {{ health.heartbeat_at|when }}{% if health.phase %}, phase {{ health.phase }}{% endif %}{% if health.dry_run %} (dry run){% endif %}</li>
<li>Jobs in the last 24 h: {% for j, st in health.jobs_24h.items() %}{{ j }} {% for k, n in st.items() %}{{ n }} {{ k }}{% if not loop.last %}/{% endif %}{% endfor %}{% if not loop.last %}; {% endif %}{% else %}none{% endfor %}</li>
<li>Failing news sources: {{ health.failing_sources|join(', ') or 'none' }}</li>
{% for e in health.recent_errors %}<li class="mut">{{ e.at|when_short }} {{ e.job }}: {{ e.error }}</li>{% endfor %}</ul>

<h2>Cost per day</h2>
{% if costs %}<div class="tw"><table><tr><th>Day (UTC)</th><th>Model calls</th><th>Tokens in / out</th><th>Paid-tier equivalent</th><th>Actual spend</th></tr>
{% for c in costs %}<tr><td>{{ c.day }}</td><td class="n">{{ c.calls }}</td><td class="n">{{ c.input_tokens }} / {{ c.output_tokens }}</td><td class="n">{{ c.paid_equivalent_usd|money }}</td><td class="n">{{ (c.actual_usd + c.hosting_usd)|money }}</td></tr>{% endfor %}
</table></div>{% else %}<p class="empty">No model calls yet.</p>{% endif %}
<p class="mut">Actual spend is $0: Gemini free tier (no billing), Neon free plan, Vercel Hobby, worker on the student's own PC.</p>
{% endblock %}"""

TEMPLATES = {"base": BASE, "index": INDEX, "tiles": TILES, "summary": SUMMARY, "family": FAMILY, "operator": OPERATOR}
