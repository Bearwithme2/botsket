"""HTML pages for people and for agents that browse instead of calling the API."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, replace
from html import escape
from typing import Any
from urllib.parse import quote, urlencode

from botsket.storeapi import UA
from botsket.verdicts import MEANING

OPERATOR = "Jakub Trtík, Adamcova 1209/7, 635 00 Brno, Czech Republic · IČO 06483216"
MAIL = "hello@botsket.com"
OFFER_SITE = "https://stores.botsket.com/"

# The favicon's basket-bot, drawn inline for the header and footer.
MARK = (
    '<svg class="mark" viewBox="0 0 32 32" aria-hidden="true">'
    '<rect width="32" height="32" rx="7" fill="#0b5fff"/>'
    '<path d="M8.5 13a7.5 7 0 0 1 15 0" fill="none" stroke="#fff" stroke-width="2.4" '
    'stroke-linecap="round"/>'
    '<rect x="4" y="12.5" width="24" height="3.5" rx="1.75" fill="#fff"/>'
    '<path d="M6.5 15h19l-2.1 10.3a2 2 0 0 1-1.96 1.6H10.56a2 2 0 0 1-1.96-1.6z" fill="#fff"/>'
    '<circle cx="12.5" cy="20.75" r="2.1" fill="#0b5fff"/>'
    '<circle cx="19.5" cy="20.75" r="2.1" fill="#0b5fff"/></svg>'
)
SEARCH_ICON = (
    '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">'
    '<circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" stroke-width="2"/>'
    '<path d="m20 20-3.6-3.6" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>'
    "</svg>"
)

# What the background agents carry: a box and a bottle, two fruits, a tall pack and a box,
# nothing yet.
CARGO = (
    '<rect class="c1" x="29" y="61" width="10" height="9" rx="1.5"/>'
    '<rect class="c2" x="42" y="57" width="6" height="13" rx="2"/>',
    '<circle class="c3" cx="34" cy="65" r="5"/><circle class="c2" cx="45" cy="65.5" r="4.5"/>',
    '<rect class="c3" x="31" y="56" width="7" height="14" rx="2"/>'
    '<rect class="c1" x="40" y="62" width="11" height="8" rx="1.5"/>',
    "",
)

# Shared shading for the agents: a lit orb and a soft glow around it.
BOT_DEFS = (
    '<svg class="defs"><defs>'
    '<radialGradient id="bk-orb" cx="35%" cy="28%" r="78%">'
    '<stop offset="0" class="s-hi"/><stop offset="1" class="s-acc"/></radialGradient>'
    '<radialGradient id="bk-glow"><stop offset="0" class="s-acc" stop-opacity=".5"/>'
    '<stop offset="1" class="s-acc" stop-opacity="0"/></radialGradient>'
    "</defs></svg>"
)


def bot(cargo: str) -> str:
    """A floating orb agent, the way AI assistants are drawn now, carrying a shopping basket."""
    return (
        '<svg viewBox="0 0 80 96">'
        '<circle cx="40" cy="34" r="33" fill="url(#bk-glow)"/>'
        '<g class="cart">'
        f"{cargo}"
        '<path class="arm" d="M20 40c-6 8-3 22 6 30M60 40c6 8 3 22-6 30"/>'
        '<rect class="bk" x="22" y="69" width="36" height="5" rx="2.5"/>'
        '<path class="bk" d="M24 74h32l-3 13a2.5 2.5 0 0 1-2.45 2H29.45a2.5 2.5 0 0 1-2.45-2z"/>'
        '<path class="weave" d="M32 76.5v10M40 76.5v10M48 76.5v10"/>'
        "</g>"
        '<path class="ant" d="M40 12V5"/><circle class="tip" cx="40" cy="4.5" r="3"/>'
        '<circle cx="40" cy="34" r="22" fill="url(#bk-orb)"/>'
        '<ellipse class="shine" cx="31" cy="22" rx="6" ry="3.5" transform="rotate(-30 31 22)"/>'
        '<rect class="face" x="24" y="26" width="32" height="18" rx="9"/>'
        '<path class="eye" d="M30.5 35.5q4-6 8 0M42.5 35.5q4-6 8 0"/>'
        '<path class="smile" d="M36.5 39q3.5 3.5 7 0"/>'
        '<ellipse class="cheek" cx="28.5" cy="40" rx="2.6" ry="1.6"/>'
        '<ellipse class="cheek" cx="52.5" cy="40" rx="2.6" ry="1.6"/>'
        "</svg>"
    )


# Lanes: height on screen, width, seconds to cross, start offset, heading left, cargo, where the
# agent stays put when the visitor asks for reduced motion, seconds per bob, and blink offset.
BOT_LANES = (
    ("5%", 120, 52, -6, False, 0, "8vw", 4.2, -1),
    ("23%", 96, 74, -30, True, 1, "70vw", 5.1, -3),
    ("42%", 140, 60, -20, False, 2, "38vw", 4.6, -2),
    ("58%", 104, 66, -44, True, 3, "84vw", 3.8, -4),
    ("73%", 128, 56, -12, False, 1, "20vw", 5.4, -0.5),
    ("86%", 92, 80, -50, True, 0, "55vw", 4.4, -2.5),
)
BOTS = (
    f'<div class="bots" aria-hidden="true">{BOT_DEFS}'
    + "".join(
        f'<div class="bot{" back" if back else ""}" style="--y:{y};--s:{s}px;--d:{d}s;'
        f'--delay:{delay}s;--x:{x};--f:{f}s;--b:{b}s"><div class="drift"><div class="hover">'
        f"{bot(CARGO[c])}</div></div></div>"
        for y, s, d, delay, back, c, x, f, b in BOT_LANES
    )
    + "</div>"
)

# No web fonts and no scripts: the privacy page promises nothing loads from elsewhere.
CSS = """
:root { color-scheme:light; --bg:#f6f7f9; --surface:#fff; --fg:#121826; --muted:#5d6675;
  --line:#e2e5ea; --accent:#0b5fff; --accent-soft:#e9f0ff; --neutral:#eef0f3;
  --ok:#1a7f37; --ok-bg:#e6f4ea; --warn:#8a5d00; --warn-bg:#fdf1d6; --bad:#b42318;
  --bad-bg:#fde7e5; --shadow:0 1px 2px rgba(16,24,40,.05), 0 1px 3px rgba(16,24,40,.06);
  --bots:.24; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { color-scheme:dark;
  --bg:#0c0f13; --surface:#141920; --fg:#e7eaee; --muted:#9aa3ae; --line:#252c35;
  --accent:#6b9bff; --accent-soft:#16223b; --neutral:#1c222a; --ok:#4ac26b; --ok-bg:#12261a;
  --warn:#e3b341; --warn-bg:#2a2112; --bad:#ff7b72; --bad-bg:#2c1615; --shadow:none;
  --bots:.3; } }
:root[data-theme="dark"] { color-scheme:dark; --bg:#0c0f13; --surface:#141920; --fg:#e7eaee;
  --muted:#9aa3ae; --line:#252c35; --accent:#6b9bff; --accent-soft:#16223b; --neutral:#1c222a;
  --ok:#4ac26b; --ok-bg:#12261a; --warn:#e3b341; --warn-bg:#2a2112; --bad:#ff7b72;
  --bad-bg:#2c1615; --shadow:none; --bots:.3; }
* { box-sizing:border-box; }
html { -webkit-text-size-adjust:100%; }
body { margin:0; color:var(--fg); min-height:100vh; display:flex; flex-direction:column;
  background:radial-gradient(1100px 380px at 50% -140px, var(--accent-soft), transparent 75%)
    no-repeat, var(--bg);
  font:16.5px/1.6 system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", sans-serif; }
a { color:var(--accent); text-underline-offset:2px; }
header.site, main, footer.site { position:relative; z-index:1; }

/* Shopping agents floating behind the page. Fixed and clipped, so they never widen it. */
.bots { position:fixed; inset:0; overflow:hidden; pointer-events:none; z-index:0;
  opacity:var(--bots); }
.bots .defs { position:absolute; width:0; height:0; }
.bot { position:absolute; left:0; top:var(--y); width:var(--s);
  animation:fly var(--d) linear var(--delay) infinite; }
.bot.back { animation-name:fly-back; }
.bot .drift { animation:drift calc(var(--f) * 3.1) ease-in-out var(--delay) infinite alternate; }
.bot .hover { animation:hover var(--f) ease-in-out var(--b) infinite; }
.bot svg { display:block; width:100%; height:auto; overflow:visible; }
.bot.back svg { transform:scaleX(-1); }
.bots .s-acc { stop-color:var(--accent); }
.bots .s-hi { stop-color:color-mix(in srgb, var(--accent) 30%, #fff); }
.bot .shine { fill:#fff; opacity:.55; }
.bot .face { fill:#0d1420; }
.bot .eye, .bot .smile { fill:none; stroke:#d9f2ff; stroke-width:3; stroke-linecap:round; }
.bot .smile { stroke-width:2.4; }
.bot .eye { transform-box:fill-box; transform-origin:center;
  animation:blink 6s ease-in-out var(--b) infinite; }
.bot .cheek { fill:#ff8fb1; opacity:.75; }
.bot .ant { fill:none; stroke:var(--accent); stroke-width:2.4; stroke-linecap:round; }
.bot .tip { fill:var(--accent); animation:pulse 2.4s ease-in-out var(--b) infinite; }
.bot .arm { fill:none; stroke:var(--accent); stroke-width:4; stroke-linecap:round; }
.bot .bk { fill:var(--muted); }
.bot .weave { fill:none; stroke:var(--bg); stroke-width:1.6; opacity:.5; }
.bot .c1 { fill:var(--warn); } .bot .c2 { fill:var(--ok); } .bot .c3 { fill:var(--bad); }
.bot .cart { transform-origin:40px 36px;
  animation:swing calc(var(--f) / 2) ease-in-out var(--b) infinite alternate; }
@keyframes fly { from { transform:translateX(-160px); }
  to { transform:translateX(calc(100vw + 60px)); } }
@keyframes fly-back { from { transform:translateX(calc(100vw + 60px)); }
  to { transform:translateX(-160px); } }
@keyframes drift { from { transform:translateY(-28px); } to { transform:translateY(28px); } }
@keyframes hover { 0%, 100% { transform:translateY(0) rotate(-4deg); }
  50% { transform:translateY(-12px) rotate(4deg); } }
@keyframes swing { from { transform:rotate(-6deg); } to { transform:rotate(6deg); } }
@keyframes blink { 0%, 94%, 100% { transform:scaleY(1); } 97% { transform:scaleY(.12); } }
@keyframes pulse { 50% { opacity:.35; } }
@media (prefers-reduced-motion: reduce) {
  .bot, .bot * { animation:none !important; }
  .bot { transform:translateX(var(--x)); }
}
.in, main { max-width:980px; margin:0 auto; padding:0 20px; }
main { padding-bottom:72px; flex:1 0 auto; width:100%; }
header.site { border-bottom:1px solid var(--line); }
header.site .in { display:flex; align-items:center; justify-content:space-between; gap:8px 16px;
  flex-wrap:wrap; min-height:64px; padding-top:10px; padding-bottom:10px; }
.brand { display:inline-flex; align-items:center; gap:10px; font-weight:750; font-size:19px;
  letter-spacing:-.01em; color:var(--fg); text-decoration:none; }
.brand .mark { width:30px; height:30px; flex:none; }
header.site nav { display:flex; gap:2px; flex-wrap:wrap; margin-right:-10px; }
header.site nav a { color:var(--muted); text-decoration:none; font-size:15px; font-weight:500;
  padding:6px 10px; border-radius:8px; }
header.site nav a:hover { color:var(--fg); background:var(--neutral); }
h1 { font-size:clamp(30px, 5.2vw, 48px); line-height:1.1; letter-spacing:-.025em;
  font-weight:800; margin:52px 0 14px; }
h1.compact { font-size:28px; margin:36px 0 16px; }
h2 { font-size:22px; line-height:1.25; letter-spacing:-.015em; margin:52px 0 12px; }
p.lead { font-size:19px; line-height:1.55; color:var(--muted); margin:0 0 28px; max-width:44em; }
main > p, main > ul, main > ol { max-width:46em; }
li + li { margin-top:4px; }
code { font-family:ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size:.88em;
  background:var(--neutral); padding:2px 6px; border-radius:6px; }
pre { font-family:ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size:14px;
  line-height:1.65; background:#0f1722; color:#dbe4ef; padding:16px 18px; border-radius:12px;
  white-space:pre-wrap; overflow-wrap:anywhere; margin:0 0 16px; max-width:46em; }
.card { background:var(--surface); border:1px solid var(--line); border-radius:14px;
  padding:20px 22px; box-shadow:var(--shadow); }
.card > :first-child { margin-top:0; } .card > :last-child { margin-bottom:0; }
.card pre { max-width:none; }

form.search { margin:4px 0 24px; }
form.search .row { display:flex; gap:10px; }
form.search .field { position:relative; flex:1; min-width:0; }
form.search .icon { position:absolute; left:14px; top:50%; width:20px; height:20px;
  margin-top:-10px; color:var(--muted); pointer-events:none; }
form.search .row input { width:100%; font:inherit; font-size:17px; padding:13px 14px 13px 44px;
  border:1px solid var(--line); border-radius:12px; background:var(--surface); color:var(--fg);
  box-shadow:var(--shadow); }
form.search .row input:focus { outline:none; border-color:var(--accent);
  box-shadow:0 0 0 4px var(--accent-soft); }
form.search button { font:inherit; font-size:16px; font-weight:650; padding:0 22px; border:0;
  border-radius:12px; background:#0b5fff; color:#fff; cursor:pointer; }
form.search button:hover { background:#0a52dc; }
.hero form.search .row input { padding-top:16px; padding-bottom:16px; font-size:18px; }
.filters { display:flex; flex-wrap:wrap; gap:10px 20px; align-items:center; margin-top:12px;
  padding:10px 14px; background:var(--surface); border:1px solid var(--line);
  border-radius:12px; font-size:14.5px; color:var(--muted); }
.filters label { display:inline-flex; align-items:center; gap:8px; }
.filters select, .filters input[type=number] { font:inherit; color:var(--fg);
  background-color:var(--bg); border:1px solid var(--line); border-radius:8px; padding:6px 10px; }
.filters select { appearance:none; -webkit-appearance:none; padding-right:30px;
  background-repeat:no-repeat; background-position:right 10px center; background-size:10px 7px;
  background-image:
  url("data:image/svg+xml,%3Csvg%20xmlns='http://www.w3.org/2000/svg'%20viewBox='0%200%2012%208'%3E%3Cpath%20d='M1%201.5l5%205%205-5'%20fill='none'%20stroke='%238a94a3'%20stroke-width='1.6'/%3E%3C/svg%3E");
}
.filters input[type=number] { width:6.5em; }
.filters input[type=checkbox] { width:16px; height:16px; margin:0; accent-color:#0b5fff; }

p.examples { display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin:-8px 0 32px;
  color:var(--muted); font-size:14.5px; max-width:none; }
p.examples a { padding:5px 13px; border-radius:99px; background:var(--surface);
  border:1px solid var(--line); color:var(--fg); text-decoration:none; white-space:nowrap; }
p.examples a:hover { border-color:var(--accent); color:var(--accent); }
.stats { display:grid; grid-template-columns:repeat(3, minmax(0, 1fr)); gap:12px;
  max-width:640px; }
.stats > div { background:var(--surface); border:1px solid var(--line); border-radius:12px;
  padding:12px 16px; color:var(--muted); font-size:14px; box-shadow:var(--shadow); }
.stats b { display:block; color:var(--fg); font-size:24px; line-height:1.25;
  letter-spacing:-.02em; font-variant-numeric:tabular-nums; white-space:nowrap; }

.v { display:inline-flex; align-items:center; gap:6px; font-size:12.5px; font-weight:650;
  line-height:1; padding:5px 10px 5px 8px; border-radius:99px; white-space:nowrap;
  vertical-align:middle; }
.v::before { content:""; width:7px; height:7px; border-radius:50%; background:currentColor; }
.v-clean { color:var(--ok); background:var(--ok-bg); }
.v-friction { color:var(--warn); background:var(--warn-bg); }
.v-cannot-finish { color:var(--bad); background:var(--bad-bg); }
.v-not-tested { color:var(--muted); background:var(--neutral); }
.verdicts { display:grid; grid-template-columns:repeat(auto-fit, minmax(200px, 1fr)); gap:12px; }
.verdicts .card { padding:16px 18px; }
.verdicts .card p { margin:10px 0 0; font-size:15px; color:var(--muted); }
.links { display:flex; flex-wrap:wrap; gap:10px; }
.links a { display:inline-flex; padding:7px 14px; border-radius:10px; border:1px solid var(--line);
  background:var(--bg); color:var(--fg); text-decoration:none; font-size:14.5px; font-weight:550; }
.links a:hover { border-color:var(--accent); color:var(--accent); }
.callout { background:var(--accent-soft); border-radius:14px; padding:20px 22px; margin-top:52px; }
.callout h2 { margin:0 0 8px; } .callout p { margin:0; max-width:46em; }

p.count { color:var(--muted); font-size:14.5px; margin:0 0 12px; }
p.note { color:var(--muted); }
ul.offers { list-style:none; padding:0; margin:0; display:grid; gap:10px; max-width:none; }
ul.offers li { display:flex; gap:16px; align-items:flex-start; margin:0; padding:14px;
  background:var(--surface); border:1px solid var(--line); border-radius:14px;
  box-shadow:var(--shadow); }
ul.offers li:hover { border-color:color-mix(in srgb, var(--accent) 45%, var(--line)); }
.thumb { flex:none; display:block; width:88px; height:88px; border-radius:10px; overflow:hidden;
  border:1px solid var(--line); }
.thumb img { display:block; width:100%; height:100%; object-fit:contain; }
/* The basket shows until the store's photo loads over it, and stays if it never does. */
.thumb { background-color:var(--neutral); background-repeat:no-repeat;
  background-position:center; background-size:38px; background-image:
  url("data:image/svg+xml,%3Csvg%20xmlns='http://www.w3.org/2000/svg'%20viewBox='0%200%2032%2032'%3E%3Cpath%20d='M8.5%2013a7.5%207%200%200%201%2015%200'%20fill='none'%20stroke='%239aa3ae'%20stroke-width='2.4'%20stroke-linecap='round'/%3E%3Crect%20x='4'%20y='12.5'%20width='24'%20height='3.5'%20rx='1.75'%20fill='%239aa3ae'/%3E%3Cpath%20d='M6.5%2015h19l-2.1%2010.3a2%202%200%200%201-1.96%201.6H10.56a2%202%200%200%201-1.96-1.6z'%20fill='%239aa3ae'/%3E%3C/svg%3E");
}
ul.offers .body { flex:1; min-width:0; }
ul.offers .name { display:block; color:var(--fg); font-weight:600; line-height:1.35;
  text-decoration:none; overflow-wrap:anywhere; }
ul.offers .name:hover { color:var(--accent); text-decoration:underline; }
ul.offers .line { display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; margin:6px 0; }
.price { font-weight:750; font-size:17px; font-variant-numeric:tabular-nums; }
.stock { font-size:13.5px; color:var(--ok); } .stock.out { color:var(--muted); }
ul.offers .meta { display:flex; align-items:center; gap:6px 14px; flex-wrap:wrap;
  color:var(--muted); font-size:14px; }
ul.offers .meta a { color:var(--muted); }
p.more { font-size:14.5px; margin:14px 0 0; color:var(--muted); }
h2.partial { display:flex; align-items:center; gap:12px; font-size:13px; font-weight:700;
  letter-spacing:.07em; text-transform:uppercase; color:var(--muted); margin:36px 0 4px; }
h2.partial::after { content:""; flex:1; height:1px; background:var(--line); }
h2.partial + p.note { margin:0 0 12px; font-size:14.5px; }

.table { background:var(--surface); border:1px solid var(--line); border-radius:14px;
  overflow-x:auto; box-shadow:var(--shadow); }
table { border-collapse:collapse; width:100%; font-size:15px; }
th, td { text-align:left; padding:12px 16px; border-bottom:1px solid var(--line);
  vertical-align:middle; }
th { font-size:12.5px; font-weight:650; letter-spacing:.05em; text-transform:uppercase;
  color:var(--muted); background:var(--bg); }
tbody tr:last-child td { border-bottom:0; }
tbody tr:hover { background:var(--bg); }
th.num, td.num { text-align:right; font-variant-numeric:tabular-nums; }
td .sub { display:block; color:var(--muted); font-size:13px; }
p.crumbs { margin:36px 0 -36px; font-size:14.5px; color:var(--muted); }
p.crumbs a { color:var(--muted); }
.verdict-card { border-radius:14px; padding:20px 22px; margin:8px 0 32px;
  background:var(--surface); border:1px solid var(--line); }
.verdict-card.vc-clean { background:var(--ok-bg); border-color:transparent; }
.verdict-card.vc-friction { background:var(--warn-bg); border-color:transparent; }
.verdict-card.vc-cannot-finish { background:var(--bad-bg); border-color:transparent; }
.verdict-card h2 { font-size:18px; margin:0 0 10px; }
.verdict-card .v { background:var(--surface); }
h1.store { font-size:clamp(26px, 4.2vw, 38px); }
.verdict-card p { margin:8px 0 0; max-width:46em; }
.chips { display:flex; flex-wrap:wrap; gap:8px; max-width:none; }
.chips a { padding:5px 12px; border-radius:99px; background:var(--surface);
  border:1px solid var(--line); color:var(--fg); text-decoration:none; font-size:14.5px; }
.chips a:hover { border-color:var(--accent); color:var(--accent); }
p.aside { color:var(--muted); font-size:15px; margin-top:40px; }
p.updated { color:var(--muted); font-size:15px; margin-top:40px; }
img.demo { display:block; width:100%; height:auto; border:1px solid var(--line);
  border-radius:12px; }

footer.site { border-top:1px solid var(--line); background:var(--surface); color:var(--muted);
  font-size:14px; }
footer.site .in { display:flex; flex-wrap:wrap; justify-content:space-between; gap:16px 40px;
  padding-top:28px; padding-bottom:36px; }
footer.site .brand { font-size:16px; } footer.site .brand .mark { width:24px; height:24px; }
footer.site p { margin:10px 0 0; max-width:34em; }
footer.site nav { display:flex; flex-wrap:wrap; gap:6px 18px; align-content:flex-start; }
footer.site nav a { color:var(--muted); text-decoration:none; }
footer.site nav a:hover { color:var(--fg); text-decoration:underline; }

@media (max-width:600px) {
  .in, main { padding:0 16px; }
  h1 { margin-top:36px; }
  p.lead { font-size:17.5px; }
  form.search button { padding:0 16px; }
  .stats { gap:8px; grid-template-columns:repeat(2, minmax(0, 1fr)); }
  .stats > div { padding:10px 12px; } .stats > div:last-child { grid-column:1 / -1; }
  .stats b { font-size:19px; }
  ul.offers li { gap:12px; padding:12px; }
  .thumb { width:68px; height:68px; }
  header.site nav a { font-size:14px; padding:6px 8px; }
  .bot { width:calc(var(--s) * .6); }
}
/* Brand and menu on one line on phones, instead of the menu dropping below. */
@media (max-width:440px) {
  header.site .in { flex-wrap:nowrap; gap:8px; }
  .brand { font-size:17px; gap:8px; } .brand .mark { width:26px; height:26px; }
  header.site nav { flex-wrap:nowrap; margin-right:-6px; }
  header.site nav a { font-size:13.5px; padding:6px 6px; white-space:nowrap; }
}
"""


def badge(verdict: str) -> str:
    return f'<span class="v v-{verdict.replace(" ", "-")}">{escape(verdict)}</span>'


def money(value: float) -> str:
    return f"${value:,.2f}"


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def layout(
    site: str,
    path: str,
    title: str,
    description: str,
    body: str,
    noindex: bool = False,
    jsonld: dict[str, Any] | None = None,
) -> str:
    robots = '<meta name="robots" content="noindex">\n' if noindex else ""
    ld = (
        f'<script type="application/ld+json">{json.dumps(jsonld, ensure_ascii=False)}</script>\n'
        if jsonld
        else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<meta name="description" content="{escape(description)}">
<link rel="canonical" href="{escape(site + path)}">
<link rel="icon" href="/favicon.ico" sizes="32x32">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="alternate" type="text/plain" href="/llms.txt" title="llms.txt">
{robots}{ld}<style>{CSS}</style>
</head>
<body>
{BOTS}
<header class="site"><div class="in">
  <a class="brand" href="/">{MARK}<span>Botsket</span></a>
  <nav><a href="/stores">Stores</a><a href="/#agents">For agents</a>
  <a href="/bot">Our crawler</a></nav>
</div></header>
<main>
{body}
</main>
<footer class="site"><div class="in">
  <div>
    <a class="brand" href="/">{MARK}<span>Botsket</span></a>
    <p>Botsket lists products and links to the stores. It sells nothing and takes no payment.</p>
    <p>{escape(OPERATOR)}</p>
  </div>
  <nav><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="/support">Support</a>
  <a href="mailto:{MAIL}">{MAIL}</a></nav>
</div></footer>
</body>
</html>
"""


@dataclass(frozen=True)
class Filters:
    """The search page's filters, as they appear in its URL (the same names as /api/search)."""

    max_price: float | None = None
    agent_checkout: str = "any"  # any | not_blocked | clean
    sort: str = "relevance"  # relevance | price
    in_stock_only: bool = True
    store: str | None = None

    def url(self, q: str, **changes: Any) -> str:
        f = replace(self, **changes)
        params = [("q", q)]
        if f.max_price is not None:
            params.append(("max_price", f"{f.max_price:g}"))
        if f.agent_checkout != "any":
            params.append(("agent_checkout", f.agent_checkout))
        if f.sort != "relevance":
            params.append(("sort", f.sort))
        if not f.in_stock_only:
            params.append(("in_stock_only", "0"))
        if f.store:
            params.append(("store", f.store))
        # Every link we generate says so; a search without via=link was typed into the form.
        params.append(("via", "link"))
        return "/search?" + urlencode(params)


def options(name: str, current: str, choices: list[tuple[str, str]]) -> str:
    opts = "".join(
        f'<option value="{v}"{" selected" if v == current else ""}>{escape(label)}</option>'
        for v, label in choices
    )
    return f'<select name="{name}">{opts}</select>'


def search_form(q: str = "", filters: Filters | None = None, store: str | None = None) -> str:
    """The search box; with filters on the search page, scoped to one store on its page."""
    extra = (
        f'<input type="hidden" name="store" value="{escape(store)}">'
        if store and filters is None
        else ""
    )
    if filters is not None:
        price = "" if filters.max_price is None else f"{filters.max_price:g}"
        checkout = options(
            "agent_checkout",
            filters.agent_checkout,
            [
                ("any", "any store"),
                ("not_blocked", 'hide "cannot finish"'),
                ("clean", "clean only"),
            ],
        )
        sort = options(
            "sort", filters.sort, [("relevance", "best match"), ("price", "lowest price")]
        )
        # Unchecked sends nothing, which the API reads as in_stock_only=true.
        stock = "" if filters.in_stock_only else " checked"
        store = (
            f'<input type="hidden" name="store" value="{escape(filters.store)}">'
            if filters.store
            else ""
        )
        extra = f"""<div class="filters">
<label>Max price $<input type="number" name="max_price" min="0" step="any" inputmode="decimal"
 value="{price}" placeholder="any"></label>
<label>Agent checkout {checkout}</label>
<label>Sort {sort}</label>
<label><input type="checkbox" name="in_stock_only" value="0"{stock}> include out of stock</label>
{store}</div>"""
    return (
        '<form class="search" action="/search" method="get" role="search"><div class="row">'
        f'<div class="field">{SEARCH_ICON}'
        f'<input name="q" value="{escape(q)}" '
        'placeholder="Search products, e.g. leather dog collar" aria-label="Search products"></div>'
        f"<button>Search</button></div>{extra}</form>"
    )


# Searches that find full matches in the index as of 2026-10-30.
EXAMPLES = (
    "soy wax",
    "dog collar",
    "leather holster",
    "beeswax",
    "aurifil thread",
    "camping stove",
)


def home(site: str, stores: int, products: int, crawled: str | None) -> str:
    when = (crawled or "")[:10] or "not yet"
    examples = " ".join(
        f'<a href="/search?{escape(urlencode({"q": e, "via": "link"}))}">{escape(e)}</a>'
        for e in EXAMPLES
    )
    verdicts = "".join(
        f'<div class="card">{badge(v)}<p>{escape(MEANING[v])}</p></div>'
        for v in ("clean", "friction", "cannot finish", "not tested")
    )
    body = f"""
<section class="hero">
<h1>Product search for AI shopping agents</h1>
<p class="lead">Botsket indexes independent US online stores and tells your agent which of
them it can actually check out at. Search it yourself: every result links to the store and says
whether an agent can buy there.</p>
{search_form()}
<p class="examples">Try {examples}</p>
<div class="stats">
  <div><b>{stores:,}</b>stores</div>
  <div><b>{products:,}</b>products</div>
  <div><b>{escape(when)}</b>last full crawl</div>
</div>
</section>

<h2>What "agent checkout" means</h2>
<p>We send a scripted browser down a shopping agent's buying path at each store, from the home
page to the card form, and record what stops it.</p>
<div class="verdicts">{verdicts}</div>

<h2 id="agents">For agents</h2>
<div class="card">
<p>MCP server (Streamable HTTP, no sign-in): <code>{escape(site)}/mcp</code>. Tools:
<code>search_products</code>, <code>get_offer</code>, <code>get_store</code>.</p>
<p>Plain HTTP, JSON:</p>
<pre>GET {escape(site)}/api/search?q=leather+dog+collar&amp;max_price=20
GET {escape(site)}/api/offers/{{store}}/{{product_id}}   (re-checks the live price)
GET {escape(site)}/api/stores/{{store}}</pre>
<p class="links"><a href="/openapi.json">OpenAPI</a> <a href="/llms.txt">llms.txt</a>
<a href="/support">Connecting an assistant</a></p>
</div>

<section class="callout">
<h2>For store owners</h2>
<p>Botsket reads the public product list WooCommerce publishes at
<code>/wp-json/wc/store/v1/products</code>, once a week. See <a href="/bot">how our crawler
works and how to opt out</a>. If your checkout stops agents, <a href="{OFFER_SITE}">we can
fix that</a>.</p>
</section>
"""
    return layout(
        site,
        "/",
        "Botsket · Product search for AI shopping agents",
        "Search products from independent US stores, with a per-store verdict on whether an AI "
        "agent can check out. MCP server and JSON API.",
        body,
        jsonld={
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": "Botsket",
            "url": site + "/",
            "potentialAction": {
                "@type": "SearchAction",
                "target": site + "/search?q={q}",
                "query-input": "required name=q",
            },
        },
    )


def offer_item(o: dict[str, Any]) -> str:
    price = money(o["price"]) + (f" – {money(o['price_max'])}" if o.get("price_max") else "")
    url = escape(o["url"])
    thumb = (
        f'<a class="thumb" href="{url}" rel="nofollow" tabindex="-1" aria-hidden="true">'
        f'<img src="{escape(o["image"])}" alt="" loading="lazy" referrerpolicy="no-referrer"></a>'
        if o.get("image")
        else '<span class="thumb ph" aria-hidden="true"></span>'
    )
    stock = (
        '<span class="stock">in stock</span>'
        if o["in_stock"]
        else '<span class="stock out">out of stock</span>'
    )
    store = o["store"]
    return f"""<li>{thumb}<div class="body">
<a class="name" href="{url}" rel="nofollow">{escape(o["name"])}</a>
<div class="line"><span class="price">{price}</span>{stock}</div>
<div class="meta"><a href="/stores/{quote(store["domain"])}">{escape(store["name"])}</a>
<span>agent checkout {badge(store["agent_checkout"])}</span></div>
</div></li>"""


def offer_list(offers: list[dict[str, Any]]) -> str:
    return '<ul class="offers">' + "".join(offer_item(o) for o in offers) + "</ul>"


def search_page(
    site: str,
    q: str,
    offers: list[dict[str, Any]],
    filters: Filters,
    more_from: list[str],
    store_name: str | None,
) -> str:
    only = (
        f'<p class="note">Only {escape(store_name or filters.store)} · '
        f'<a href="{escape(filters.url(q, store=None))}">all stores</a></p>'
        if filters.store
        else ""
    )
    full = [o for o in offers if o.get("matched_all_words") is not False]
    partial = [o for o in offers if o.get("matched_all_words") is False]
    if not q:
        results = "<p>Type what you are looking for.</p>"
    elif not offers:
        results = f"<p>No products found for <b>{escape(q)}</b>"
        if filters != Filters():
            plain = "/search?" + urlencode({"q": q, "via": "link"})
            results += f' with these filters. <a href="{escape(plain)}">Search without them</a>'
        results += ".</p>"
    else:
        n_stores = len({o["store"]["domain"] for o in offers})
        results = (
            f'<p class="count">{plural(len(offers), "offer")} from {plural(n_stores, "store")}</p>'
        )
        results += offer_list(full) if full else ""
        if more_from:
            names = {o["store"]["domain"]: o["store"]["name"] for o in full}
            links = " · ".join(
                f'<a href="{escape(filters.url(q, store=d))}">{escape(names.get(d, d))}</a>'
                for d in more_from
            )
            results += f'<p class="more">More matches at {links}</p>'
        if partial:
            if full:
                results += (
                    '<h2 class="partial">Partial matches</h2>'
                    '<p class="note">These match some of the words you searched for.</p>'
                )
            else:
                results += (
                    f'<p class="note">Nothing matches every word of <b>{escape(q)}</b>. '
                    "These match some of them.</p>"
                )
            results += offer_list(partial)
    body = f'<h1 class="compact">Search</h1>{search_form(q, filters)}{only}{results}'
    return layout(
        site,
        "/search",
        f"{q} · Botsket" if q else "Search · Botsket",
        "Botsket product search results.",
        body,
        noindex=True,
    )


def stores_page(site: str, rows: list[sqlite3.Row]) -> str:
    trs = "".join(
        f'<tr><td><a href="/stores/{quote(r["domain"])}">{escape(r["name"] or r["domain"])}</a>'
        f'<span class="sub">{escape(r["domain"])}</span></td>'
        f'<td class="num">{r["products"]:,}</td><td>{badge(r["verdict"])}</td></tr>'
        for r in rows
    )
    body = f"""<h1>Stores</h1>
<p class="lead">{len(rows)} independent US stores in the index, with what our test agent found
at each checkout.</p>
<div class="table"><table><thead><tr><th>Store</th><th class="num">Products</th>
<th>Agent checkout</th></tr></thead><tbody>{trs}</tbody></table></div>"""
    return layout(
        site,
        "/stores",
        "Stores · Botsket",
        "Independent US online stores in Botsket, with an agent-checkout verdict for each.",
        body,
    )


def store_page(site: str, r: sqlite3.Row, categories: list[str]) -> str:
    name = r["name"] or r["domain"]
    blocks = r["blocks_agents"]
    tested = (r["verdict_at"] or "")[:10]
    blocked_line = (
        f"<p>It turns away these shopping agents: {escape(blocks)}.</p>" if blocks else ""
    )
    note = f"<p>What we saw: {escape(r['verdict_note'])}</p>" if r["verdict_note"] else ""
    chips = "".join(
        f'<a href="/search?{escape(urlencode(dict(q=c, store=r["domain"], via="link")))}">'
        f"{escape(c)}</a>"
        for c in categories
    )
    cats = f'<h2>Top categories</h2><p class="chips">{chips}</p>' if categories else ""
    slug = r["verdict"].replace(" ", "-")
    body = f"""<p class="crumbs"><a href="/stores">Stores</a> /</p>
<h1 class="store">{escape(name)}</h1>
<p class="lead"><a href="{escape(r["base_url"])}/" rel="nofollow">{escape(r["domain"])}</a> ·
{r["products"]:,} products in the index · crawled {escape((r["crawled_at"] or "")[:10])}</p>
<div class="verdict-card vc-{slug}">
<h2>Can an AI agent buy here?</h2>
<p>{badge(r["verdict"])} {escape(MEANING[r["verdict"]])}
{f"Tested {escape(tested)}." if tested else ""}</p>
{note}{blocked_line}
</div>
{search_form(store=r["domain"])}
{cats}
<p class="aside">Run this store? <a href="{OFFER_SITE}">See what stops agents at your
checkout</a>, or <a href="/bot">opt out of Botsket</a>.</p>"""
    return layout(
        site,
        f"/stores/{quote(r['domain'])}",
        f"{name}: can an AI agent buy here? · Botsket",
        f"Agent checkout at {r['domain']}: {r['verdict']}. {MEANING[r['verdict']]}",
        body,
        jsonld={
            "@context": "https://schema.org",
            "@type": "OnlineStore",
            "name": name,
            "url": r["base_url"] + "/",
        },
    )


def bot_page(site: str) -> str:
    body = f"""<h1>BotsketBot</h1>
<p class="lead">The crawler behind Botsket, a product search for AI shopping agents.</p>
<p>It identifies itself as:</p>
<pre>{escape(UA)}</pre>

<h2>What it reads</h2>
<ul>
  <li><code>/robots.txt</code>, before anything else.</li>
  <li>The public WooCommerce Store API product list, <code>/wp-json/wc/store/v1/products</code>,
  100 products per request, trimmed to name, link, SKU, price, stock, categories, brand and the
  first image.</li>
  <li>The site name from <code>/wp-json/</code>.</li>
  <li>A single product from the same API when an agent asks Botsket to re-check its price.</li>
</ul>
<p>It never loads your pages, carts or checkout, and keeps no product descriptions. Now and then
we open a handful of product pages, as <code>BotsketQA</code>, to check that our prices match
yours.</p>

<h2>How often</h2>
<p>A full pass once a week, one request at a time per store with a 3-second pause between
requests. Live price checks are limited to one request every few seconds per store.</p>

<h2>Opting out</h2>
<p>Add this to your robots.txt and your products leave the index on the next pass:</p>
<pre>User-agent: BotsketBot
Disallow: /</pre>
<p>Or email <a href="mailto:{MAIL}">{MAIL}</a> with your domain and we remove the store within
24 hours.</p>

<h2>Separate from our checkout test</h2>
<p>The agent-checkout verdicts come from a different tool that walks a store's buying path
in a browser, the way a shopping agent does. It runs rarely, a store at a time, and adds at most
one product to a cart. It never places an order.</p>

<h2>What we log</h2>
<p>When agents or people use Botsket we record the query, the user agent and a salted hash of the
IP address, to count usage. No accounts, no cookies.</p>
"""
    return layout(
        site,
        "/bot",
        "BotsketBot · Botsket",
        "What BotsketBot reads, how often, and how a store opts out.",
        body,
    )


UPDATED = "30 October 2026"


def privacy_page(site: str) -> str:
    body = f"""<h1>Privacy</h1>
<p class="lead">Botsket keeps as little as it can: no accounts, no cookies, no tracking
scripts, and no IP addresses.</p>

<h2>Who is responsible</h2>
<p>{escape(OPERATOR)}. Contact: <a href="mailto:{MAIL}">{MAIL}</a>.</p>

<h2>What we record when Botsket is used</h2>
<p>For each search, offer check or store lookup, whether it comes from a person on this site,
from the JSON API or from an AI assistant through MCP, we record:</p>
<ul>
  <li>the time, and what was asked: the search words and filters, or the offer or store;</li>
  <li>the user-agent string the browser or client sends, and for MCP the client's name and
  version (for example "ChatGPT");</li>
  <li>a salted one-way hash of the IP address, so we can count how many different callers
  there are. The IP address itself is not stored, and our web server keeps no access log.</li>
</ul>
<p>We do not ask for, and do not want, names, email addresses, payment details or other
personal data in searches.</p>
<p>If you email us, we keep your message and address to answer you, for up to 12 months after
the conversation ends. Our email runs on Google Workspace.</p>

<h2>Why</h2>
<p>To count how much Botsket is used and by which assistants, to learn what people and agents
look for so the index covers it, and to keep the service working and free of abuse. The legal
basis is our legitimate interest in running and improving the service (GDPR Art. 6(1)(f)).</p>

<h2>Who receives it</h2>
<p>Nobody else. The usage records stay on our server, hosted by Oracle Cloud in Germany; email
is handled by Google Workspace. Both work under their data processing terms. We do not sell,
share or advertise with any of it.</p>

<h2>How long</h2>
<p>Usage records are deleted after 90 days.</p>

<h2>Links to stores</h2>
<p>Product links lead to the stores' own sites and carry <code>utm_source=botsket</code>, so a
store can see in its analytics that a visit came through Botsket. What happens on a store's site
is covered by that store's privacy policy.</p>

<h2>Store data</h2>
<p>Product listings come from each store's public WooCommerce product API. Stores can opt out,
see <a href="/bot">our crawler</a>.</p>

<h2>Your rights</h2>
<p>You can ask for access to, correction or deletion of data about you, and object to its use,
by writing to <a href="mailto:{MAIL}">{MAIL}</a>. Because we keep only a hash of the IP address,
we usually cannot tell which records are yours. You can also complain to the Czech data
protection authority, the Úřad pro ochranu osobních údajů (uoou.gov.cz).</p>

<p class="updated">Last updated {UPDATED}.</p>
"""
    return layout(site, "/privacy", "Privacy · Botsket", "What Botsket records and why.", body)


def terms_page(site: str) -> str:
    body = f"""<h1>Terms of use</h1>
<p class="lead">Botsket is a free product search. It links to stores; it does not sell
anything.</p>

<h2>What Botsket does</h2>
<p>Botsket lists products from independent US online stores and reports what our test agent
found at each store's checkout. Botsket is not a party to any purchase: it takes no orders and
no payments, and does not deliver anything. Any purchase is between you and the store, on the
store's own terms.</p>

<h2>Accuracy</h2>
<p>Product data comes from the stores and is refreshed weekly; asking for a single offer
re-checks it with the store. It can still be out of date or wrong, so confirm price, stock and
shipping on the store's site before you buy. Agent-checkout results describe what our test agent
saw on the date shown, not a promise about any later visit.</p>

<h2>Using Botsket</h2>
<p>You may use the site, the JSON API and the MCP server, including through AI assistants and
other automated clients, for free. Do not overload the service, try to break it, or use it to
harm the stores listed. We may limit or block traffic that does.</p>

<h2>No warranty</h2>
<p>Botsket is provided as it is, without warranties. To the extent the law allows, we are not
liable for losses that come from using it, including from relying on a price, a stock level or a
checkout result, or from a purchase at a listed store.</p>

<h2>Store owners</h2>
<p>Stores can leave the index at any time; see <a href="/bot">our crawler</a>.</p>

<h2>Changes and law</h2>
<p>We may change these terms; the date below shows the latest version. Czech law applies.</p>

<h2>Contact</h2>
<p>{escape(OPERATOR)} · <a href="mailto:{MAIL}">{MAIL}</a></p>

<p class="updated">Last updated {UPDATED}.</p>
"""
    return layout(site, "/terms", "Terms · Botsket", "Terms of use for Botsket.", body)


def support_page(site: str) -> str:
    body = f"""<h1>Support</h1>
<p class="lead">Email <a href="mailto:{MAIL}">{MAIL}</a>. We answer within two working
days.</p>
<ul>
  <li><b>Wrong price, stock or link:</b> send the offer id (for example
  <code>upco.com/86483</code>) or the product link.</li>
  <li><b>Connecting an assistant:</b> the MCP server is <code>{escape(site)}/mcp</code>
  (Streamable HTTP, no sign-in). See <a href="/llms.txt">llms.txt</a> and
  <a href="/#agents">For agents</a>.</li>
  <li><b>Store owners:</b> to leave the index, see <a href="/bot">our crawler</a>. To get your
  checkout working for AI agents, see <a href="{OFFER_SITE}">stores.botsket.com</a>.</li>
  <li><b>Privacy requests:</b> see <a href="/privacy">Privacy</a>.</li>
</ul>
"""
    return layout(site, "/support", "Support · Botsket", "How to get help with Botsket.", body)


def demo_page(site: str) -> str:
    body = f"""<h1>Botsket in ChatGPT</h1>
<p class="lead">A walkthrough of the Botsket MCP server (<code>{escape(site)}/mcp</code>)
connected to ChatGPT, recorded on {UPDATED}.</p>
<img class="demo" src="/review/demo.gif" alt="ChatGPT using Botsket: product search, a store's
checkout verdict, and a live price re-check">
<h2>What it shows</h2>
<ol>
  <li><b>"Use Botsket to find tealight candle wicks under $10."</b> ChatGPT calls
  <code>search_products</code> and shows the matching offer with price, stock, store and link.</li>
  <li><b>"Ask Botsket whether an AI agent can check out at sewsweetness.com."</b> ChatGPT calls
  <code>get_store</code>: cannot finish, a reCAPTCHA on checkout, and the store blocks
  ChatGPT's shopping agent.</li>
  <li><b>"On Botsket, find a lithium golf cart battery under $1,000, only from stores where AI
  agents aren't blocked at checkout, and re-check the price of the best one."</b> ChatGPT calls
  <code>search_products</code> with the checkout filter, then <code>get_offer</code>, which asks
  the store for the live price.</li>
</ol>
<p>No sign-in is needed: the server is public and read-only.</p>
"""
    return layout(
        site, "/review/demo", "Demo · Botsket", "Botsket used from ChatGPT.", body, noindex=True
    )


def not_found(site: str, path: str) -> str:
    return layout(
        site,
        path,
        "Not found · Botsket",
        "Page not found.",
        f"<h1>Not found</h1><p>Nothing at {escape(path)}.</p>{search_form()}",
        noindex=True,
    )
