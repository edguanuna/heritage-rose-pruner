"""Phone-to-Mac pruning server for your home Wi-Fi.

Run it on the Mac, open the printed address on your phone (same Wi-Fi), pick the rose type,
take a photo, and the tap-to-zoom result comes back in about 15-20 seconds.

    .venv/bin/python server.py                 # passcode is generated and printed
    ROSE_PASSCODE=1234 .venv/bin/python server.py

Nothing is deployed: the server only listens on your local network, and every request
needs the passcode so nobody else on the Wi-Fi can spend your API credit. Results are also
saved on the Mac in my_out/phone/.
"""

from __future__ import annotations

import hmac
import html
import os
import secrets
import socket
import subprocess
import time
from datetime import datetime
from pathlib import Path

import anthropic
from flask import Flask, Response, request

import prune
from rose_rules import ROSE_TYPES

PORT = int(os.environ.get("ROSE_PORT", "8000"))
PASSCODE = os.environ.get("ROSE_PASSCODE") or f"{secrets.randbelow(10**6):06d}"
SAVE_DIR = Path(__file__).parent / "my_out" / "phone"

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024  # iPhone photos are ~2-8 MB
client = anthropic.Anthropic()


@app.get("/")
def home():
    return Response(UPLOAD_PAGE, mimetype="text/html")


@app.post("/prune")
def do_prune():
    if not hmac.compare_digest(request.form.get("passcode", "").strip(), PASSCODE):
        return error_page("Wrong passcode. It's printed in the Terminal window on your Mac.", 403)
    rose_type = request.form.get("rose_type", "")
    if rose_type not in [*ROSE_TYPES, prune.UNKNOWN]:
        return error_page("Pick a rose type first.", 400)
    photo = request.files.get("photo")
    if not photo or not photo.filename:
        return error_page("Take or choose a photo first.", 400)

    started = time.time()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    SAVE_DIR.mkdir(parents=True, exist_ok=True)
    original = SAVE_DIR / f"{stamp}_photo{Path(photo.filename).suffix.lower() or '.jpg'}"
    photo.save(original)
    try:
        img = prune.load_for_claude(original)
    except Exception:
        return error_page("Couldn't read that photo. Try taking it again.", 400)
    try:
        answer = prune.ask_claude(client, img, rose_type)
    except (anthropic.APIError, RuntimeError, ValueError) as e:
        print(f"[{stamp}] Claude request failed: {e}")
        return error_page("Claude couldn't process this photo. Try again in a moment.", 502)

    page = prune.interactive_html(img, answer, f"Rose {stamp}", home_link="/")
    (SAVE_DIR / f"{stamp}_cuts.html").write_text(page, encoding="utf-8")
    (SAVE_DIR / f"{stamp}_cuts.json").write_text(__import__("json").dumps(answer, indent=2, ensure_ascii=False))
    u = answer["_usage"]
    print(f"[{stamp}] {len(answer['cuts'])} cuts, {answer['rose_type']}"
          f"{' (guessed)' if answer['guessed_type'] else ''}, {time.time() - started:.1f}s, "
          f"{u['input_tokens']} in / {u['output_tokens']} out")
    return Response(page, mimetype="text/html")


@app.errorhandler(413)
def too_big(_):
    return error_page("That photo is too large (over 40 MB).", 413)


def error_page(message: str, status: int):
    body = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Problem</title>
<style>body{{background:#161616;color:#eee;font:17px/1.5 -apple-system,sans-serif;padding:24px}}
a{{color:#e6c878;font-weight:600}}</style></head>
<body><p>{html.escape(message)}</p><p><a href="/">&larr; Try again</a></p></body></html>"""
    return Response(body, status=status, mimetype="text/html")


UPLOAD_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="apple-mobile-web-app-capable" content="yes">
<title>Rose pruning</title>
<style>
  :root { --red:#e01e1e; --gold:#e6c878; --bg:#161616; --card:#232323; --text:#eee; --muted:#aaa; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--text);
         font:17px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  main { max-width:520px; margin:0 auto; padding:20px 16px 40px; }
  h1 { font-size:24px; margin:0 0 4px; }
  .sub { color:var(--muted); margin:0 0 20px; }
  h2 { font-size:15px; color:var(--gold); text-transform:uppercase; letter-spacing:.04em; margin:22px 0 8px; }
  .types label { display:flex; align-items:center; gap:12px; background:var(--card); border:2px solid transparent;
                 border-radius:12px; padding:14px; margin-bottom:8px; cursor:pointer; }
  .types input { width:22px; height:22px; accent-color:var(--red); flex:none; }
  .types label:has(input:checked) { border-color:var(--red); }
  .types small { display:block; color:var(--muted); font-size:14px; }
  .photo { display:block; text-align:center; background:var(--card); border:2px dashed #555; border-radius:12px;
           padding:22px 14px; cursor:pointer; font-weight:600; }
  .photo input { display:none; }
  #preview { display:none; width:100%; border-radius:12px; margin-top:10px; }
  .pass { width:100%; font:inherit; padding:12px; border-radius:10px; border:1px solid #555; background:var(--card);
          color:var(--text); letter-spacing:.2em; }
  button[type=submit] { width:100%; margin-top:24px; font:inherit; font-weight:700; font-size:19px; padding:16px;
                        border:0; border-radius:12px; background:var(--red); color:#fff; }
  button[type=submit]:disabled { opacity:.45; }
  #wait { position:fixed; inset:0; background:rgba(16,16,16,.94); display:none; place-items:center; text-align:center;
          padding:24px; }
  #wait.on { display:grid; }
  .spin { width:54px; height:54px; border:5px solid #444; border-top-color:var(--red); border-radius:50%;
          margin:0 auto 18px; animation:spin 1s linear infinite; }
  @keyframes spin { to { transform:rotate(360deg); } }
</style>
</head>
<body>
<main>
  <h1>Rose pruning</h1>
  <p class="sub">Take a photo of the whole bush. Results in about 20 seconds.</p>
  <form id="f" action="/prune" method="post" enctype="multipart/form-data">
    <h2>What type of rose?</h2>
    <div class="types">
      <label><input type="radio" name="rose_type" value="hybrid_tea" required>
        <span>Hybrid tea / grandiflora<small>Upright, long stems, one big flower per stem</small></span></label>
      <label><input type="radio" name="rose_type" value="shrub">
        <span>Floribunda / shrub<small>Bushy, flowers in clusters (Knock Out, Flower Carpet, Drift)</small></span></label>
      <label><input type="radio" name="rose_type" value="heritage">
        <span>Heritage<small>Old garden rose, often large or climbing</small></span></label>
      <label><input type="radio" name="rose_type" value="unknown">
        <span>I don't know<small>We'll make our best guess from the photo</small></span></label>
    </div>

    <h2>Photo</h2>
    <label class="photo" id="photoLabel">📷 Take or choose a photo
      <input type="file" name="photo" id="photo" accept="image/*" required></label>
    <img id="preview" alt="">

    <h2>Passcode</h2>
    <input class="pass" type="password" name="passcode" id="passcode" inputmode="numeric" autocomplete="off"
           placeholder="Shown on your Mac" required>

    <button type="submit" id="go">Show me where to cut</button>
  </form>
</main>

<div id="wait"><div><div class="spin"></div>
  <p style="font-size:19px;font-weight:600;margin:0">Finding the cuts…</p>
  <p style="color:#aaa;margin:6px 0 0"><span id="secs">0</span> s · usually 15–20 s</p></div></div>

<script>
  const $ = id => document.getElementById(id);
  // Remember the passcode and last rose type on this phone.
  $('passcode').value = localStorage.getItem('rosePass') || '';
  const lastType = localStorage.getItem('roseType');
  if (lastType) { const r = document.querySelector(`input[value="${lastType}"]`); if (r) r.checked = true; }

  $('photo').addEventListener('change', e => {
    const file = e.target.files[0]; if (!file) return;
    $('photoLabel').firstChild.textContent = '📷 Retake or choose another';
    const url = URL.createObjectURL(file);
    $('preview').src = url; $('preview').style.display = 'block';
  });

  $('f').addEventListener('submit', () => {
    localStorage.setItem('rosePass', $('passcode').value.trim());
    const t = document.querySelector('input[name=rose_type]:checked'); if (t) localStorage.setItem('roseType', t.value);
    $('go').disabled = true;
    $('wait').classList.add('on');
    const start = Date.now();
    setInterval(() => { $('secs').textContent = Math.round((Date.now() - start) / 1000); }, 500);
  });
  // Coming back with the Back button: clear the waiting screen.
  window.addEventListener('pageshow', () => { $('wait').classList.remove('on'); $('go').disabled = false; });
</script>
</body>
</html>
"""


def lan_addresses() -> list[str]:
    addrs = []
    for iface in ("en0", "en1"):
        ip = subprocess.run(["ipconfig", "getifaddr", iface], capture_output=True, text=True).stdout.strip()
        if ip:
            addrs.append(ip)
    if not addrs:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.168.0.1", 9))  # no packet is sent; picks the LAN interface
                addrs.append(s.getsockname()[0])
        except OSError:
            pass
    return addrs


if __name__ == "__main__":
    host_name = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True).stdout.strip()
    print("\nRose pruning server is running. On your phone (same Wi-Fi), open:")
    for ip in lan_addresses():
        print(f"   http://{ip}:{PORT}")
    if host_name:
        print(f"   http://{host_name}.local:{PORT}")
    print(f"\nPasscode: {PASSCODE}")
    print("Keep this window open. Press Ctrl+C to stop.\n")
    app.run(host="0.0.0.0", port=PORT, threaded=True)
