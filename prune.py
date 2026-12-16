"""Rose pruning prototype for San Diego.

Asks what type of rose it is (or "I don't know"), sends the photo and the pruning rules to
Claude in one request, and draws the cuts onto the photo with when to make them.

Usage:
    python prune.py photos/zephirine_5691.jpg              # asks for the rose type
    python prune.py photos/*.jpg --rose-type heritage
    python prune.py photos/*.jpg --rose-type unknown       # Claude picks one of the three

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

from rose_rules import ROSE_TYPES, SYSTEM_PROMPT, WHEN_OPTIONS

MODEL = "claude-opus-5-5"
# Thinking depth. Lower = fewer output tokens, but cut placement may get less careful.
EFFORT = "medium"
# Claude 4.7+ high-resolution vision limits (Anthropic "vision coordinates" docs).
MAX_EDGE, MAX_VISUAL_TOKENS = 2576, 4784
UNKNOWN = "unknown"


# ---------- answer format ----------

def answer_schema(rose_type: str) -> dict:
    """Cuts only. The type field is added only when the user picked "I don't know"."""
    cut = {
        "type": "object",
        "properties": {
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "when": {"type": "string", "enum": WHEN_OPTIONS},
        },
        "required": ["x", "y", "when"],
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
    answer.setdefault("rose_type", rose_type)
    answer["guessed_type"] = rose_type == UNKNOWN
    u = response.usage
    answer["_usage"] = {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens}
    return answer


# ---------- drawing ----------

CUT_COLOR = (230, 30, 30)


def _font(size: int):
    for name in ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/System/Library/Fonts/Helvetica.ttc",
                 "/Library/Fonts/Arial.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def draw_cuts(img: Image.Image, answer: dict) -> Image.Image:
    w, h = img.size
    s = max(w, h) / 1000
    out_img = img.copy()
    d = ImageDraw.Draw(out_img)
    num_font = _font(int(26 * s))
    cuts = answer["cuts"]

    for i, cut in enumerate(cuts, 1):
        cx, cy = max(0, min(cut["x"], w - 1)), max(0, min(cut["y"], h - 1))
        r = 16 * s
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(255, 255, 255), width=int(7 * s))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=CUT_COLOR, width=int(4 * s))
        # numbered badge, kept inside the image
        br = 20 * s
        bx = min(max(cx + 38 * s, br), w - br)
        by = min(max(cy - 38 * s, br), h - br)
        d.line([(cx, cy), (bx, by)], fill=(255, 255, 255), width=int(3 * s))
        d.ellipse([bx - br, by - br, bx + br, by + br], fill=CUT_COLOR, outline=(255, 255, 255), width=int(3 * s))
        d.text((bx, by), str(i), font=num_font, fill=(255, 255, 255), anchor="mm")

    # Side panel: rose type, then cut numbers grouped by when.
    head, body = _font(int(24 * s)), _font(int(20 * s))
    type_label = ROSE_TYPES[answer["rose_type"]]
    lines = [(type_label + (" (best guess)" if answer["guessed_type"] else ""), head, (255, 255, 255)), ("", body, None)]
    if not cuts:
        lines.append(("No cuts needed.", body, (255, 255, 255)))
    for when in WHEN_OPTIONS:
        nums = [str(i) for i, c in enumerate(cuts, 1) if c["when"] == when]
        if nums:
            lines.append((when, head, (230, 200, 120)))
            lines.append(("Cut " + ", ".join(nums), body, (255, 255, 255)))
            lines.append(("", body, None))

    margin = int(24 * s)
    text_w = max(font.getlength(text) for text, font, _ in lines if text)
    panel_w = max(int(w * 0.3), int(text_w) + 2 * margin)
    out = Image.new("RGB", (w + panel_w, h), (24, 24, 24))
    out.paste(out_img, (0, 0))
    pd = ImageDraw.Draw(out)
    y = margin
    for text, font, color in lines:
        if text:
            pd.text((w + margin, y), text, font=font, fill=color)
        y += int(font.size * 1.45)
    return out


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
        try:
            answer = ask_claude(client, load_for_claude(photo), rose_type)
        except (anthropic.APIError, RuntimeError, ValueError) as e:
            print(f"{photo.name}: failed: {e}", file=sys.stderr)
            failures += 1
            continue
        img = load_for_claude(photo)
        stem = args.out / f"{photo.stem}_cuts"
        draw_cuts(img, answer).save(stem.with_suffix(".png"))
        stem.with_suffix(".json").write_text(json.dumps(answer, indent=2, ensure_ascii=False))
        u = answer["_usage"]
        guess = f" (guessed {answer['rose_type']})" if answer["guessed_type"] else ""
        print(f"{photo.name}: {len(answer['cuts'])} cuts{guess}; "
              f"{u['input_tokens']} in / {u['output_tokens']} out -> {stem}.png")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
