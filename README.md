# Heritage rose pruning prototype

Send a photo of a heritage (old garden) rose to Claude with a set of pruning rules written for heritage roses. Get back a numbered list of cuts, drawn onto the photo.

This is step 1 of the plan: Claude only, no segmentation. It tells you how far vision alone gets before adding SAM.

## Files

- `prune.py`: resizes the photo to the size Claude sees it at (so the coordinates line up), calls `claude-opus-5-5` with structured JSON output, and draws the canes and cuts.
- `heritage_rules.py`: the pruning knowledge (the system prompt) plus notes for 14 heritage classes. Have a rosarian review this file; it shapes the advice more than anything else.
- `photos/`: test photos from Wikimedia Commons (credits in `photos/CREDITS.md`).
- `out/`: results. For each photo: `_plan.png` (annotated), `_plan.md` (steps) and `_plan.json` (raw plan).

## Run

```bash
ant auth login   # or set ANTHROPIC_API_KEY
python3 -m venv .venv && .venv/bin/pip install anthropic pillow pydantic
.venv/bin/python prune.py photos/*.jpg --rose-class bourbon --variety "Zéphirine Drouhin" --month December
```

`--rose-class` is one of: alba, bourbon, centifolia, china, damask, gallica, hybrid_perpetual, moss, noisette, portland, rambler, rugosa, species, tea.

## Notes

- Requests use the server-side refusal fallback (`fallbacks: "default"`), so a declined request is retried on another model. Delete those two lines in `ask_claude` to turn it off.
- Each photo costs roughly 5–6k input tokens plus the output (about $0.05–0.15 per photo at Opus 5.5 prices).
