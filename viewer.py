"""Writes the interactive result page: the photo with numbered cuts; tap a cut to zoom in
and see how to make it (a bud guide for shortening cuts, a base-cut guide for removals).

One self-contained HTML file per photo (the photo is embedded), so it can be opened on a
computer or sent to a phone with no server.
"""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path

from PIL import Image

from rose_rules import HOW_TO_CUT, ROSE_TYPES, WHEN_OPTIONS


def write_page(img: Image.Image, answer: dict, badges: list[tuple[float, float]], path: Path, title: str) -> None:
    path.write_text(render_page(img, answer, badges, title), encoding="utf-8")


def render_page(img: Image.Image, answer: dict, badges: list[tuple[float, float]], title: str,
                home_link: str | None = None) -> str:
    """The page as an HTML string. `home_link` adds a "New photo" link (used by the server)."""
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    data = {
        "title": title,
        "w": img.width,
        "h": img.height,
        "rose": ROSE_TYPES[answer["rose_type"]],
        "guessed": answer["guessed_type"],
        "whenOrder": WHEN_OPTIONS,
        "howToCut": HOW_TO_CUT,
        "cuts": [
            {"n": i, "x": c["x"], "y": c["y"], "bx": round(bx), "by": round(by),
             "when": c["when"], "kind": c.get("kind", "shorten"), "why": c["why"]}
            for i, (c, (bx, by)) in enumerate(zip(answer["cuts"], badges), 1)
        ],
    }
    home = (f'<a class="home" href="{_esc(home_link)}">&larr; New photo</a>' if home_link else "")
    return (TEMPLATE
            .replace("__TITLE__", _esc(title))
            .replace("__HOME__", home)
            .replace("__IMG__", base64.standard_b64encode(buf.getvalue()).decode())
            .replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/")))


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  :root { --red:#e01e1e; --gold:#e6c878; --bg:#161616; --card:#232323; --text:#eee; --muted:#aaa; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--text);
         font:16px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  main { max-width:1100px; margin:0 auto; padding:16px; display:grid; gap:16px;
         grid-template-columns:minmax(0,1.2fr) minmax(0,1fr); align-items:start; }
  @media (max-width:760px) { main { grid-template-columns:1fr; padding:10px; } }
  h1 { font-size:20px; margin:0 0 2px; }
  .sub { color:var(--muted); font-size:14px; margin:0; }
  #stage { position:relative; width:100%; overflow:hidden; border-radius:12px; background:#000;
           touch-action:manipulation; }
  #world { position:absolute; inset:0; transform-origin:0 0; transition:transform .45s ease; }
  #world img, #world svg { position:absolute; inset:0; width:100%; height:100%; display:block; }
  .badge { cursor:pointer; outline:none; }
  .badge:focus-visible circle { stroke:var(--gold); }
  .badge circle { fill:var(--red); stroke:#fff; }
  .badge text { fill:#fff; font-weight:700; text-anchor:middle; dominant-baseline:central; pointer-events:none; }
  .ring { fill:none; stroke:var(--red); }
  .ring-halo { fill:none; stroke:#fff; }
  .leader { stroke:#fff; }
  .zoomed .badge, .zoomed .leader { opacity:0; pointer-events:none; }
  .zoomed .ring, .zoomed .ring-halo { opacity:.25; }
  .zoomed .ring.active { opacity:1; animation:pulse 1.2s ease-in-out infinite; }
  .zoomed .ring-halo.active { opacity:1; }
  @keyframes pulse { 50% { stroke-opacity:.35; } }
  .hint { color:var(--muted); font-size:13px; margin:6px 2px 0; }
  .card { background:var(--card); border-radius:12px; padding:14px 16px; }
  .when { color:var(--gold); font-weight:700; margin:12px 0 6px; }
  .when:first-child { margin-top:0; }
  .cutbtn { display:flex; gap:10px; align-items:flex-start; width:100%; text-align:left; background:none;
            border:0; color:var(--text); font:inherit; padding:8px 6px; border-radius:8px; cursor:pointer; }
  .cutbtn:hover, .cutbtn:focus-visible { background:#2e2e2e; outline:none; }
  .num { flex:none; width:26px; height:26px; border-radius:50%; background:var(--red); color:#fff;
         font-weight:700; font-size:14px; display:grid; place-items:center; border:2px solid #fff; }
  .tag { display:inline-block; font-size:12px; color:#111; background:var(--gold); border-radius:6px;
         padding:1px 7px; margin-right:6px; font-weight:600; }
  #back { font:inherit; background:#333; color:var(--text); border:1px solid #555; border-radius:8px;
          padding:7px 12px; cursor:pointer; }
  .nav { display:flex; gap:8px; margin-bottom:12px; }
  .nav button:disabled { opacity:.4; cursor:default; }
  .guide svg { width:100%; max-width:360px; height:auto; display:block; margin:8px auto; }
  .guide p { margin:6px 0; }
  details { margin-top:4px; }
  summary { cursor:pointer; color:var(--gold); font-weight:700; }
  details ul { margin:8px 0 0; padding-left:20px; }
  [hidden] { display:none !important; }
  .home { display:inline-block; color:var(--gold); text-decoration:none; font-weight:600; margin-bottom:8px; }
</style>
</head>
<body>
<main>
  <section>
    <div id="stage"><div id="world">
      <img id="photo" alt="Rose bush with the cuts marked" src="data:image/jpeg;base64,__IMG__">
      <svg id="marks"></svg>
    </div></div>
    <p class="hint" id="hint">Tap a number to zoom in on that cut.</p>
  </section>

  <section>
    <div style="margin-bottom:12px">
      __HOME__
      <h1 id="rose"></h1>
      <p class="sub" id="guess"></p>
    </div>

    <div class="card" id="list"></div>

    <div class="card" id="detail" hidden>
      <div class="nav">
        <button id="back" type="button">&larr; Whole bush</button>
        <button id="prev" type="button" class="navbtn" style="font:inherit;background:#333;color:#eee;border:1px solid #555;border-radius:8px;padding:7px 12px">&lsaquo; Prev</button>
        <button id="next" type="button" class="navbtn" style="font:inherit;background:#333;color:#eee;border:1px solid #555;border-radius:8px;padding:7px 12px">Next &rsaquo;</button>
      </div>
      <div style="display:flex;gap:10px;align-items:center">
        <span class="num" id="dnum"></span>
        <div><span class="tag" id="dwhen"></span><strong id="dkind"></strong></div>
      </div>
      <p id="dwhy" style="margin:10px 0 4px"></p>
      <div class="guide" id="dguide"></div>
    </div>

    <div class="card" style="margin-top:12px">
      <details>
        <summary>How to make each cut</summary>
        <ul id="how"></ul>
      </details>
    </div>
  </section>
</main>

<script id="data" type="application/json">__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent);
const $ = id => document.getElementById(id);
const NS = 'http://www.w3.org/2000/svg';
const ZOOM = 3;
const S = Math.max(D.w, D.h) / 1000;            // stroke/size scale in photo pixels

// ---------- header, list, how-to ----------
$('rose').textContent = D.rose;
$('guess').textContent = D.guessed ? 'Best guess from the photo' : 'Rose type you chose';
for (const t of D.howToCut) { const li = document.createElement('li'); li.textContent = t; $('how').append(li); }

function renderList() {
  const list = $('list'); list.innerHTML = '';
  if (!D.cuts.length) { list.textContent = 'No cuts needed.'; return; }
  for (const when of D.whenOrder) {
    const group = D.cuts.filter(c => c.when === when);
    if (!group.length) continue;
    const h = document.createElement('div'); h.className = 'when'; h.textContent = when; list.append(h);
    for (const c of group) {
      const b = document.createElement('button'); b.className = 'cutbtn'; b.type = 'button';
      b.innerHTML = `<span class="num">${c.n}</span><span></span>`;
      b.lastChild.textContent = c.why;
      b.onclick = () => select(c.n);
      list.append(b);
    }
  }
}

// ---------- photo + marks ----------
const stage = $('stage'), world = $('world'), svg = $('marks');
stage.style.aspectRatio = `${D.w} / ${D.h}`;
svg.setAttribute('viewBox', `0 0 ${D.w} ${D.h}`);

function el(tag, attrs, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  parent.append(e); return e;
}
const ringR = 16 * S, badgeR = 26 * S;
const rings = {};
for (const c of D.cuts) {
  el('line', {x1:c.x, y1:c.y, x2:c.bx, y2:c.by, class:'leader', 'stroke-width':3*S}, svg);
  const halo = el('circle', {cx:c.x, cy:c.y, r:ringR, class:'ring-halo', 'stroke-width':7*S}, svg);
  const ring = el('circle', {cx:c.x, cy:c.y, r:ringR, class:'ring', 'stroke-width':4*S}, svg);
  rings[c.n] = [halo, ring];
}
for (const c of D.cuts) {             // badges last so they sit on top
  const g = el('g', {class:'badge', tabindex:0, role:'button', 'aria-label':`Cut ${c.n}`}, svg);
  el('circle', {cx:c.bx, cy:c.by, r:badgeR, 'stroke-width':3*S}, g);
  const t = el('text', {x:c.bx, y:c.by, 'font-size':30*S}, g); t.textContent = c.n;
  g.addEventListener('click', () => select(c.n));
  g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') select(c.n); });
}

// ---------- zoom ----------
let current = null;
function zoomTo(c) {
  const px = c.x / D.w * 100, py = c.y / D.h * 100;
  // translate (in % of the stage) so the cut sits in the middle, without showing past the edges
  let tx = 50 - px * ZOOM, ty = 50 - py * ZOOM;
  tx = Math.min(0, Math.max(100 - 100 * ZOOM, tx));
  ty = Math.min(0, Math.max(100 - 100 * ZOOM, ty));
  world.style.transform = `translate(${tx}%, ${ty}%) scale(${ZOOM})`;
  stage.classList.add('zoomed');
}
function zoomOut() { world.style.transform = ''; stage.classList.remove('zoomed'); }

function select(n) {
  const c = D.cuts.find(c => c.n === n); if (!c) return;
  current = n;
  for (const [k, [h, r]] of Object.entries(rings)) { const on = +k === n; h.classList.toggle('active', on); r.classList.toggle('active', on); }
  zoomTo(c);
  $('list').hidden = true; $('detail').hidden = false;
  $('dnum').textContent = c.n;
  $('dwhen').textContent = c.when;
  $('dkind').textContent = c.kind === 'remove_at_base' ? 'Remove at the base' : 'Shorten this cane';
  $('dwhy').textContent = c.why;
  $('dguide').innerHTML = c.kind === 'remove_at_base' ? BASE_GUIDE : BUD_GUIDE;
  const i = D.cuts.indexOf(c);
  $('prev').disabled = i === 0; $('next').disabled = i === D.cuts.length - 1;
  $('hint').textContent = 'The pulsing circle is the cut. Tap “Whole bush” to zoom back out.';
}
function deselect() {
  current = null; zoomOut();
  for (const [h, r] of Object.values(rings)) { h.classList.remove('active'); r.classList.remove('active'); }
  $('list').hidden = false; $('detail').hidden = true;
  $('hint').textContent = 'Tap a number to zoom in on that cut.';
}
$('back').onclick = deselect;
$('prev').onclick = () => { const i = D.cuts.findIndex(c => c.n === current); if (i > 0) select(D.cuts[i - 1].n); };
$('next').onclick = () => { const i = D.cuts.findIndex(c => c.n === current); if (i < D.cuts.length - 1) select(D.cuts[i + 1].n); };
stage.addEventListener('click', e => { if (current !== null && e.target === $('photo')) deselect(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && current !== null) deselect(); });

// ---------- guides (fixed drawings, not from Claude) ----------
const BUD_GUIDE = `
<svg viewBox="0 0 320 300" role="img" aria-label="Cut 6 mm above an outward-facing bud at 45 degrees">
  <defs><marker id="ah" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">
    <path d="M0,0 L10,5 L0,10 z" fill="#e6c878"/></marker></defs>
  <!-- removed top of cane (faded) -->
  <path d="M120,10 L160,10 L160,90 L120,130 Z" fill="#555" opacity=".55"/>
  <!-- kept cane: the cut top slopes down at 45 degrees, away from the bud on the right -->
  <path d="M120,138 L160,98 L160,290 L120,290 Z" fill="#4f9a4f"/>
  <!-- thorns -->
  <path d="M120,230 l-10,6 l10,2 z M160,250 l10,5 l-10,3 z M120,175 l-9,4 l9,3 z" fill="#a04040"/>
  <!-- leaf scar (crescent) and bud -->
  <path d="M158,172 q14,10 26,4" stroke="#d9c9a0" stroke-width="4" fill="none" stroke-linecap="round"/>
  <path d="M160,146 q16,3 20,18 q-10,4 -20,0 z" fill="#c8485a"/>
  <!-- the cut line, 45 degrees, just above the bud -->
  <line x1="104" y1="154" x2="176" y2="82" stroke="#e01e1e" stroke-width="5" stroke-linecap="round"/>
  <!-- 6 mm gap marker -->
  <line x1="200" y1="98" x2="200" y2="146" stroke="#ddd" stroke-width="2"/>
  <line x1="194" y1="98" x2="206" y2="98" stroke="#ddd" stroke-width="2"/>
  <line x1="194" y1="146" x2="206" y2="146" stroke="#ddd" stroke-width="2"/>
  <text x="212" y="127" fill="#ddd" font-size="15">6 mm (¼ in)</text>
  <!-- labels -->
  <text x="188" y="168" fill="#eee" font-size="15">bud</text>
  <text x="192" y="196" fill="#bbb" font-size="13">leaf scar under it</text>
  <text x="18" y="90" fill="#e01e1e" font-size="15" font-weight="700">cut at 45°</text>
  <line x1="196" y1="232" x2="296" y2="232" stroke="#e6c878" stroke-width="3" marker-end="url(#ah)"/>
  <text x="182" y="258" fill="#e6c878" font-size="14">outside of the bush</text>
</svg>
<p><strong>Find a bud first.</strong> Look at or just below the circled spot for a small bump that points
<em>away</em> from the middle of the bush. It sits just above a leaf or a crescent-shaped leaf scar.</p>
<p>Cut about 6&nbsp;mm (¼&nbsp;in) above it, sloping down away from the bud. Can't see a bud? Cut just above the
nearest leaf or leaf scar; a hidden bud there will usually grow.</p>`;

const BASE_GUIDE = `
<svg viewBox="0 0 380 240" role="img" aria-label="Remove the cane flush at its base">
  <rect x="0" y="190" width="380" height="50" fill="#4a3426"/>
  <!-- canes that stay -->
  <path d="M34,190 Q44,110 24,20" stroke="#6a8f4a" stroke-width="16" fill="none"/>
  <path d="M346,190 Q338,100 360,25" stroke="#6a8f4a" stroke-width="16" fill="none"/>
  <!-- cane being removed -->
  <path d="M150,170 L150,30" stroke="#8a8a7a" stroke-width="18" stroke-dasharray="10 8" opacity=".7"/>
  <rect x="138" y="176" width="24" height="14" fill="#7a5a40"/>
  <line x1="112" y1="176" x2="188" y2="176" stroke="#e01e1e" stroke-width="5" stroke-linecap="round"/>
  <text x="196" y="166" fill="#e01e1e" font-size="15" font-weight="700">cut here</text>
  <text x="196" y="184" fill="#ddd" font-size="13">flush, no stub</text>
  <text x="172" y="64" fill="#bbb" font-size="13">whole cane</text>
  <text x="172" y="81" fill="#bbb" font-size="13">comes out</text>
</svg>
<p><strong>No bud needed.</strong> Follow this cane down to where it starts and cut it off flush, leaving no stub.
Use a small pruning saw if it's thicker than your thumb.</p>`;

renderList();
</script>
</body>
</html>
"""
