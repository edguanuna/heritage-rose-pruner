"""Rose pruning prototype for San Diego.

Asks what type of rose it is (or "I don't know"), sends the photo and the pruning rules to
Claude in one request, and draws the cuts onto the photo with when to make them and a
one-sentence reason for each. Reads JPEG, PNG and iPhone HEIC photos.

Usage:
    python prune.py ~/Downloads/rose1.HEIC                     # asks for the rose type
    python prune.py photos/*.jpg --rose-type heritage
    python prune.py photos/*.jpg --rose-type unknown           # Claude picks one of the three

Outputs, per photo, in out/: <name>_cuts.png (annotated) and <name>_cuts.json
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import sys
from pathlib import Path

import anthropic
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pillow_heif import register_heif_opener

from rose_rules import HOW_TO_CUT, ROSE_TYPES, SYSTEM_PROMPT, WHEN_OPTIONS
from viewer import render_page, write_page

register_heif_opener()  # lets Pillow open iPhone .HEIC photos

MODEL = "claude-opus-5-5"
# Thinking depth. Lower = fewer output tokens, but cut placement may get less careful.
EFFORT = "medium"
# Claude 4.7+ high-resolution vision limits (Anthropic "vision coordinates" docs).
MAX_EDGE, MAX_VISUAL_TOKENS = 2576, 4784
UNKNOWN = "unknown"
CUT_KINDS = ["shorten", "remove_at_base"]


# ---------- answer format ----------

def answer_schema(rose_type: str) -> dict:
    """Cuts only. When the user picked "I don't know", a required `rose_type` field is
    added, limited to the three preset types: this is where Claude's guess comes from."""
    cut = {
        "type": "object",
        "properties": {
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "when": {"type": "string", "enum": WHEN_OPTIONS},
            "kind": {"type": "string", "enum": CUT_KINDS},
            "why": {"type": "string", "description": "One plain sentence, at most 15 words."},
        },
        "required": ["x", "y", "when", "kind", "why"],
        "additionalProperties": False,
    }
    props: dict = {"cuts": {"type": "array", "items": cut}}
    required = ["cuts"]
    if rose_type == UNKNOWN:
        props = {"rose_type": {"type": "string", "enum": list(ROSE_TYPES)}, **props}
        required.insert(0, "rose_type")
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


# ---------- image handling ----------

def resized_size(width: int, height: int, max_edge: int = MAX_EDGE, max_tokens: int = MAX_VISUAL_TOKENS) -> tuple[int, int]:
    """The size Claude would resize an image to. Resizing to it ourselves keeps Claude's
    coordinates lined up with the image we draw on."""
    def fits(w, h):
        return (math.ceil(w / 28) * 28 <= max_edge and math.ceil(h / 28) * 28 <= max_edge
                and math.ceil(w / 28) * math.ceil(h / 28) <= max_tokens)
    if fits(width, height):
        return width, height
    if height > width:
        h, w = resized_size(height, width, max_edge, max_tokens)
        return w, h
    aspect = width / height
    lo, hi = 1, width
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if fits(mid, max(round(mid / aspect), 1)):
            lo = mid
        else:
            hi = mid
    return lo, max(round(lo / aspect), 1)


def load_for_claude(path: Path) -> Image.Image:
    img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    size = resized_size(*img.size)
    return img if size == img.size else img.resize(size, Image.LANCZOS)


def to_b64_jpeg(img: Image.Image) -> str:
    # Re-encoding drops the photo's metadata (including GPS location) before upload.
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return base64.standard_b64encode(buf.getvalue()).decode()


# ---------- Claude call (one pass) ----------

def ask_claude(client: anthropic.Anthropic, img: Image.Image, rose_type: str) -> dict:
    w, h = img.size
    if rose_type == UNKNOWN:
        type_line = "The owner doesn't know the rose type. Pick the most likely of the three, then mark its cuts."
    else:
        type_line = f"Rose type: {rose_type} ({ROSE_TYPES[rose_type]})."
    text = f"{type_line} The image is {w} x {h} pixels. Mark the pruning cuts."

    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": answer_schema(rose_type)}},
        system=SYSTEM_PROMPT,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": to_b64_jpeg(img)}},
                {"type": "text", "text": text},
            ],
        }],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError(f"Claude declined this request: {response.stop_details}")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("Response hit max_tokens before the answer was complete.")

    answer = json.loads(next(b.text for b in response.content if b.type == "text"))
    # If the user chose a type, the answer has no rose_type field: fill in their choice.
    answer.setdefault("rose_type", rose_type)
    answer["guessed_type"] = rose_type == UNKNOWN
    u = response.usage
    answer["_usage"] = {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens}
    return answer


# ---------- drawing ----------

CUT_COLOR = (230, 30, 30)
PANEL_BG = (24, 24, 24)


def _font(size: int):
    for name in ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/System/Library/Fonts/Helvetica.ttc",
                 "/Library/Fonts/Arial.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _wrap(text: str, font, max_w: float) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if font.getlength(trial) <= max_w or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + ([line] if line else [])


def place_badges(points: list[tuple[float, float]], ring_r: float, badge_r: float,
                 w: int, h: int, s: float) -> list[tuple[float, float]]:
    """Put each numbered badge near its cut without covering another badge or cut ring.
    Tries directions around the cut, moving further out until a free spot is found."""
    obstacles = [(x, y, ring_r) for x, y in points]
    gap = 6 * s
    angles = [-45, -135, 45, 135, -90, 90, 0, 180, -22, -158, 22, 158]
    placed = []
    for cx, cy in points:
        best = None
        for dist in (40, 70, 100, 135, 175, 220):
            for a in angles:
                bx = min(max(cx + math.cos(math.radians(a)) * dist * s, badge_r), w - badge_r)
                by = min(max(cy + math.sin(math.radians(a)) * dist * s, badge_r), h - badge_r)
                if all(math.dist((bx, by), (ox, oy)) >= badge_r + orad + gap for ox, oy, orad in obstacles):
                    best = (bx, by)
                    break
            if best:
                break
        best = best or (min(cx + 40 * s, w - badge_r), max(cy - 40 * s, badge_r))
        placed.append(best)
        obstacles.append((best[0], best[1], badge_r))
    return placed


def draw_cut_diagram(d: ImageDraw.ImageDraw, x: int, y: int, size: int):
    """Small fixed diagram: a cane with an outward bud and a 45° cut sloping away from it."""
    cane_w = size * 0.22
    cx = x + size * 0.42
    top, bottom = y, y + size
    bud_y = y + size * 0.55
    cut_hi = bud_y - size * 0.12              # cut starts just above the bud...
    cut_lo = cut_hi + cane_w                  # ...and drops one cane-width across: 45°
    left, right = cx - cane_w / 2, cx + cane_w / 2
    # removed part (faded) and kept part of the cane
    d.polygon([(left, top), (right, top), (right, cut_hi), (left, cut_lo)], fill=(80, 80, 80))
    d.polygon([(left, cut_lo), (right, cut_hi), (right, bottom), (left, bottom)], fill=(70, 150, 70))
    # outward-facing bud on the right side
    d.polygon([(right, bud_y - size * 0.06), (right + size * 0.13, bud_y), (right, bud_y + size * 0.06)],
              fill=(200, 60, 80))
    # the cut line, extended a little each side
    ext = cane_w * 0.35
    d.line([(left - ext, cut_lo + ext), (right + ext, cut_hi - ext)], fill=CUT_COLOR, width=max(3, size // 30))


def draw_cuts(img: Image.Image, answer: dict) -> Image.Image:
    w, h = img.size
    s = max(w, h) / 1000
    out_img = img.copy()
    d = ImageDraw.Draw(out_img)
    num_font = _font(int(24 * s))
    cuts = answer["cuts"]

    ring_r, badge_r = 16 * s, 19 * s
    points = [(max(0, min(c["x"], w - 1)), max(0, min(c["y"], h - 1))) for c in cuts]
    badges = place_badges(points, ring_r, badge_r, w, h, s)
    for i, ((cx, cy), (bx, by)) in enumerate(zip(points, badges), 1):
        d.line([(cx, cy), (bx, by)], fill=(255, 255, 255), width=int(3 * s))
        d.ellipse([cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r], outline=(255, 255, 255), width=int(7 * s))
        d.ellipse([cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r], outline=CUT_COLOR, width=int(4 * s))
    for i, (bx, by) in enumerate(badges, 1):
        d.ellipse([bx - badge_r, by - badge_r, bx + badge_r, by + badge_r], fill=CUT_COLOR,
                  outline=(255, 255, 255), width=int(3 * s))
        d.text((bx, by), str(i), font=num_font, fill=(255, 255, 255), anchor="mm")

    # ----- side panel -----
    panel_w = int(w * 0.55)
    margin = int(24 * s)
    text_w = panel_w - 2 * margin
    head, body, small = _font(int(22 * s)), _font(int(17 * s)), _font(int(15 * s))
    lines: list[tuple[str, object, tuple | None]] = []
    type_label = ROSE_TYPES[answer["rose_type"]] + (" (best guess)" if answer["guessed_type"] else "")
    lines += [(ln, head, (255, 255, 255)) for ln in _wrap(type_label, head, text_w)]
    lines.append(("", body, None))
    if not cuts:
        lines.append(("No cuts needed.", body, (255, 255, 255)))
    for when in WHEN_OPTIONS:
        group = [(i, c) for i, c in enumerate(cuts, 1) if c["when"] == when]
        if not group:
            continue
        lines.append((when, head, (230, 200, 120)))
        for i, c in group:
            for k, ln in enumerate(_wrap(f"{i}. {c['why']}", body, text_w - 20 * s)):
                lines.append((ln if k == 0 else "     " + ln, body, (255, 255, 255)))
        lines.append(("", body, None))

    # how-to-cut box (fixed text, not from Claude)
    diag = int(110 * s)
    box_lines = [(ln, small) for item in HOW_TO_CUT for ln in _wrap("• " + item, small, text_w - diag - 40 * s)]
    box_h = int(max(diag + 50 * s, len(box_lines) * small.size * 1.4 + 60 * s))

    line_h = lambda f: int(f.size * 1.45)
    text_h = sum(line_h(f) for _, f, _ in lines)
    panel_h = max(h, margin + text_h + box_h + 2 * margin)
    out = Image.new("RGB", (w + panel_w, panel_h), PANEL_BG)
    out.paste(out_img, (0, 0))
    pd = ImageDraw.Draw(out)
    y = margin
    for text, font, color in lines:
        if text:
            pd.text((w + margin, y), text, font=font, fill=color)
        y += line_h(font)

    bx0, by0 = w + margin, max(y + margin, panel_h - box_h - margin)
    pd.rounded_rectangle([bx0, by0, bx0 + text_w, by0 + box_h], radius=int(10 * s),
                         fill=(40, 40, 40), outline=(120, 120, 120), width=max(1, int(2 * s)))
    pd.text((bx0 + 16 * s, by0 + 12 * s), "How to make each cut", font=head, fill=(230, 200, 120))
    draw_cut_diagram(pd, int(bx0 + 16 * s), int(by0 + 46 * s), diag)
    ty = by0 + 46 * s
    for ln, f in box_lines:
        pd.text((bx0 + diag + 36 * s, ty), ln, font=f, fill=(225, 225, 225))
        ty += f.size * 1.4
    return out


def _page_badges(img: Image.Image, answer: dict) -> list[tuple[float, float]]:
    """Badges for the tap-to-zoom page: larger than in the PNG so they're easy to tap."""
    w, h = img.size
    s = max(w, h) / 1000
    points = [(max(0, min(c["x"], w - 1)), max(0, min(c["y"], h - 1))) for c in answer["cuts"]]
    return place_badges(points, 16 * s, 26 * s, w, h, s)


def write_interactive(img: Image.Image, answer: dict, path: Path, title: str) -> None:
    write_page(img, answer, _page_badges(img, answer), path, title)


def interactive_html(img: Image.Image, answer: dict, title: str, home_link: str | None = None) -> str:
    return render_page(img, answer, _page_badges(img, answer), title, home_link)


# ---------- rose type choice ----------

def choose_rose_type() -> str:
    options = list(ROSE_TYPES) + [UNKNOWN]
    print("What type of rose is it?")
    for i, key in enumerate(options, 1):
        print(f"  {i}. {ROSE_TYPES.get(key, "I don't know")}")
    while True:
        pick = input("Choose 1-4: ").strip()
        if pick.isdigit() and 1 <= int(pick) <= len(options):
            return options[int(pick) - 1]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("photos", nargs="+", type=Path)
    ap.add_argument("--rose-type", choices=list(ROSE_TYPES) + [UNKNOWN],
                    help="skip the question; 'unknown' lets Claude pick")
    ap.add_argument("--out", type=Path, default=Path("out"))
    args = ap.parse_args()

    rose_type = args.rose_type or choose_rose_type()
    args.out.mkdir(parents=True, exist_ok=True)
    client = anthropic.Anthropic()
    failures = 0
    for photo in args.photos:
        img = load_for_claude(photo)
        try:
            answer = ask_claude(client, img, rose_type)
        except (anthropic.APIError, RuntimeError, ValueError) as e:
            print(f"{photo.name}: failed: {e}", file=sys.stderr)
            failures += 1
            continue
        stem = args.out / f"{photo.stem}_cuts"
        draw_cuts(img, answer).save(stem.with_suffix(".png"))
        stem.with_suffix(".json").write_text(json.dumps(answer, indent=2, ensure_ascii=False))
        write_interactive(img, answer, stem.with_suffix(".html"), photo.stem)
        u = answer["_usage"]
        guess = f" (guessed {answer['rose_type']})" if answer["guessed_type"] else ""
        print(f"{photo.name}: {len(answer['cuts'])} cuts{guess}; "
              f"{u['input_tokens']} in / {u['output_tokens']} out -> {stem}.png")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
