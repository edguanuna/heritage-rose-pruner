"""Heritage rose pruning prototype.

Sends a photo of a rose plus heritage-rose pruning rules to Claude, gets back a structured
plan (canes it sees + numbered cuts with pixel positions), and draws it onto the photo.

Usage:
    python prune.py photos/zephirine_5691.jpg --rose-class bourbon --variety "Zéphirine Drouhin"
    python prune.py photos/*.jpg --rose-class bourbon --month December

Outputs, per photo, in out/: <name>_plan.png (annotated), <name>_plan.json, <name>_plan.md
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import sys
import textwrap
from pathlib import Path

import anthropic
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydantic import BaseModel, ValidationError

from heritage_rules import ROSE_CLASSES, SYSTEM_PROMPT, class_brief

MODEL = "claude-opus-5-5"
# Claude 4.7+ high-resolution vision limits (see Anthropic "vision coordinates" docs).
MAX_EDGE, MAX_VISUAL_TOKENS = 2576, 4784


# ---------- structured output ----------

class Point(BaseModel):
    x: int
    y: int


class Cane(BaseModel):
    id: str
    path: list[Point]
    age: str  # young_green | mature | old_woody | dead | unclear
    keep: bool
    note: str


class Cut(BaseModel):
    step: int
    cane_id: str
    x: int
    y: int
    action: str  # remove_at_base | cut_back_to_live_wood | shorten_lateral | remove_twiggy_growth | shorten_cane
    instruction: str
    reason: str


class PruningPlan(BaseModel):
    what_i_see: str
    timing_advice: str
    confidence: str  # low | medium | high
    canes: list[Cane]
    cuts: list[Cut]
    leave_alone: str
    better_photo_tips: list[str]


_point = {
    "type": "object",
    "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
    "required": ["x", "y"],
    "additionalProperties": False,
}

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "what_i_see": {"type": "string", "description": "2-3 sentences: what part of the plant is visible and its overall condition."},
        "timing_advice": {"type": "string", "description": "Whether now is the right time for this class, and what to defer."},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "canes": {
            "type": "array",
            "description": "Each distinct rose cane you can trace in the photo.",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "Short label: A, B, C..."},
                    "path": {"type": "array", "items": _point, "description": "2-6 points along the cane, lowest visible point first."},
                    "age": {"type": "string", "enum": ["young_green", "mature", "old_woody", "dead", "unclear"]},
                    "keep": {"type": "boolean"},
                    "note": {"type": "string"},
                },
                "required": ["id", "path", "age", "keep", "note"],
                "additionalProperties": False,
            },
        },
        "cuts": {
            "type": "array",
            "description": "Cuts in the order the gardener should make them. Empty if nothing should be cut.",
            "items": {
                "type": "object",
                "properties": {
                    "step": {"type": "integer"},
                    "cane_id": {"type": "string"},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "action": {"type": "string", "enum": [
                        "remove_at_base", "cut_back_to_live_wood", "shorten_lateral",
                        "remove_twiggy_growth", "shorten_cane"]},
                    "instruction": {"type": "string", "description": "One short imperative sentence."},
                    "reason": {"type": "string"},
                },
                "required": ["step", "cane_id", "x", "y", "action", "instruction", "reason"],
                "additionalProperties": False,
            },
        },
        "leave_alone": {"type": "string", "description": "What the gardener should NOT cut, and why."},
        "better_photo_tips": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["what_i_see", "timing_advice", "confidence", "canes", "cuts", "leave_alone", "better_photo_tips"],
    "additionalProperties": False,
}


# ---------- image handling ----------

def resized_size(width: int, height: int, max_edge: int = MAX_EDGE, max_tokens: int = MAX_VISUAL_TOKENS) -> tuple[int, int]:
    """The size Claude would resize an image to. We resize to this ourselves so the
    coordinates Claude returns line up with the image we draw on."""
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


# ---------- Claude call ----------

def ask_claude(client: anthropic.Anthropic, img: Image.Image, rose_class: str, variety: str | None,
               month: str | None) -> PruningPlan:
    w, h = img.size
    context = [class_brief(rose_class)]
    if variety:
        context.append(f"Variety: '{variety}'.")
    if month:
        context.append(f"Month the photo was taken: {month}.")
    user_text = (
        " ".join(context)
        + f"\n\nThe image is exactly {w} x {h} pixels. Identify the rose canes you can see, then give "
        "me the pruning cuts for this plant, in order. Only mark cuts you can place confidently on a "
        "visible cane."
    )

    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "high", "format": {"type": "json_schema", "schema": PLAN_SCHEMA}},
        system=SYSTEM_PROMPT,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": to_b64_jpeg(img)}},
                {"type": "text", "text": user_text},
            ],
        }],
    )

    if response.stop_reason == "refusal":
        raise RuntimeError(f"Claude declined this request: {response.stop_details}")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("Response hit max_tokens before the plan was complete.")
    text = next(b.text for b in response.content if b.type == "text")
    u = response.usage
    print(f"  tokens: {u.input_tokens} in / {u.output_tokens} out  (model: {response.model})")
    return PruningPlan.model_validate_json(text)


# ---------- drawing ----------

AGE_COLORS = {
    "young_green": (60, 200, 80),
    "mature": (80, 160, 230),
    "old_woody": (200, 150, 60),
    "dead": (150, 150, 150),
    "unclear": (200, 200, 200),
}
CUT_COLOR = (230, 30, 30)


def _font(size: int):
    for name in ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/System/Library/Fonts/Helvetica.ttc",
                 "/Library/Fonts/Arial.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _clamp(p: Point, w: int, h: int) -> tuple[int, int]:
    return max(0, min(p.x, w - 1)), max(0, min(p.y, h - 1))


def draw_plan(img: Image.Image, plan: PruningPlan, title: str) -> Image.Image:
    w, h = img.size
    scale = max(w, h) / 1000
    base = img.copy()
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    label_font, step_font = _font(int(22 * scale)), _font(int(26 * scale))

    # Canes: translucent polylines; solid for keep, dashed-look (thinner) for remove.
    for cane in plan.canes:
        pts = [_clamp(p, w, h) for p in cane.path]
        color = AGE_COLORS.get(cane.age, (255, 255, 255))
        width = int((10 if cane.keep else 6) * scale)
        if len(pts) >= 2:
            od.line(pts, fill=color + (150,), width=width, joint="curve")
        lx, ly = pts[-1]
        od.rounded_rectangle([lx + 6, ly - 16 * scale, lx + 6 + 34 * scale, ly + 16 * scale],
                             radius=6 * scale, fill=(0, 0, 0, 170))
        od.text((lx + 6 + 17 * scale, ly), cane.id, font=label_font, fill=color + (255,), anchor="mm")

    base = Image.alpha_composite(base.convert("RGBA"), overlay)
    d = ImageDraw.Draw(base)

    # Cuts: red bar across the cane plus a numbered badge.
    canes = {c.id: c for c in plan.canes}
    for cut in sorted(plan.cuts, key=lambda c: c.step):
        cx, cy = _clamp(Point(x=cut.x, y=cut.y), w, h)
        angle = 0.0
        cane = canes.get(cut.cane_id)
        if cane and len(cane.path) >= 2:  # bar perpendicular to the nearest cane segment
            best = min(zip(cane.path, cane.path[1:]),
                       key=lambda s: math.dist((cx, cy), ((s[0].x + s[1].x) / 2, (s[0].y + s[1].y) / 2)))
            angle = math.atan2(best[1].y - best[0].y, best[1].x - best[0].x) + math.pi / 2
        half = 26 * scale
        dx, dy = math.cos(angle) * half, math.sin(angle) * half
        d.line([(cx - dx, cy - dy), (cx + dx, cy + dy)], fill=(255, 255, 255), width=int(10 * scale))
        d.line([(cx - dx, cy - dy), (cx + dx, cy + dy)], fill=CUT_COLOR, width=int(6 * scale))
        r = 20 * scale
        bx, by = cx + 34 * scale, cy - 34 * scale
        d.ellipse([bx - r, by - r, bx + r, by + r], fill=CUT_COLOR, outline=(255, 255, 255), width=int(3 * scale))
        d.text((bx, by), str(cut.step), font=step_font, fill=(255, 255, 255), anchor="mm")

    # Side panel with the numbered steps.
    panel_w = int(w * 0.62)
    body_font, head_font = _font(int(17 * scale)), _font(int(22 * scale))
    wrap = max(24, int(panel_w / (body_font.size * 0.52)))
    lines: list[tuple[str, object, tuple]] = [(title, head_font, (255, 255, 255)), ("", body_font, (0, 0, 0))]
    if plan.cuts:
        for cut in sorted(plan.cuts, key=lambda c: c.step):
            for i, ln in enumerate(textwrap.wrap(f"{cut.step}. {cut.instruction}", wrap)):
                lines.append((ln if i == 0 else "    " + ln, body_font, (255, 255, 255)))
            for ln in textwrap.wrap(f"why: {cut.reason}", wrap - 4):
                lines.append(("    " + ln, body_font, (170, 170, 170)))
    else:
        lines.append(("No cuts recommended from this photo.", body_font, (255, 255, 255)))
    lines.append(("", body_font, (0, 0, 0)))
    for ln in textwrap.wrap(f"Leave alone: {plan.leave_alone}", wrap):
        lines.append((ln, body_font, (140, 220, 140)))
    lines.append(("", body_font, (0, 0, 0)))
    for ln in textwrap.wrap(f"Timing: {plan.timing_advice}", wrap):
        lines.append((ln, body_font, (230, 200, 120)))
    lines.append(("", body_font, (0, 0, 0)))
    lines.append((f"Confidence: {plan.confidence}", body_font, (200, 200, 200)))
    legend_font = _font(int(14 * scale))
    lines.append(("Cane colours: green = young, blue = mature, tan = old, gray = dead", legend_font, (170, 170, 170)))
    lines.append(("Thick line = keep, thin line = remove. Red bar = cut here.", legend_font, (170, 170, 170)))

    line_h = int(body_font.size * 1.35)
    panel_h = max(h, int(len(lines) * line_h + 40 * scale))
    out = Image.new("RGB", (w + panel_w, panel_h), (24, 24, 24))
    out.paste(base.convert("RGB"), (0, 0))
    pd = ImageDraw.Draw(out)
    y = int(20 * scale)
    for text, font, color in lines:
        pd.text((w + int(20 * scale), y), text, font=font, fill=color)
        y += line_h
    return out


def plan_markdown(plan: PruningPlan, title: str) -> str:
    md = [f"# {title}", "", f"**What I see:** {plan.what_i_see}", "", f"**Timing:** {plan.timing_advice}", "",
          f"**Confidence:** {plan.confidence}", "", "## Cuts, in order", ""]
    if plan.cuts:
        for c in sorted(plan.cuts, key=lambda c: c.step):
            md.append(f"{c.step}. **{c.instruction}** (cane {c.cane_id}, {c.action.replace('_', ' ')}). {c.reason}")
    else:
        md.append("None from this photo.")
    md += ["", f"**Leave alone:** {plan.leave_alone}", "", "## Canes identified", ""]
    for c in plan.canes:
        md.append(f"- **{c.id}** ({c.age.replace('_', ' ')}, {'keep' if c.keep else 'remove'}): {c.note}")
    if plan.better_photo_tips:
        md += ["", "## For a better result, send", ""] + [f"- {t}" for t in plan.better_photo_tips]
    return "\n".join(md) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("photos", nargs="+", type=Path)
    ap.add_argument("--rose-class", required=True, choices=sorted(ROSE_CLASSES))
    ap.add_argument("--variety")
    ap.add_argument("--month", help="Month the photo was taken, e.g. December")
    ap.add_argument("--out", type=Path, default=Path("out"))
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    client = anthropic.Anthropic()
    failures = 0
    for photo in args.photos:
        print(f"{photo.name}:")
        img = load_for_claude(photo)
        title = f"{args.variety or ROSE_CLASSES[args.rose_class][0]}: {photo.stem}"
        try:
            plan = ask_claude(client, img, args.rose_class, args.variety, args.month)
        except (anthropic.APIError, RuntimeError, ValidationError) as e:
            print(f"  failed: {e}", file=sys.stderr)
            failures += 1
            continue
        stem = args.out / f"{photo.stem}_plan"
        draw_plan(img, plan, title).save(stem.with_suffix(".png"))
        stem.with_suffix(".json").write_text(json.dumps(plan.model_dump(), indent=2, ensure_ascii=False))
        stem.with_suffix(".md").write_text(plan_markdown(plan, title))
        print(f"  {len(plan.canes)} canes, {len(plan.cuts)} cuts, confidence {plan.confidence} -> {stem}.png")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
