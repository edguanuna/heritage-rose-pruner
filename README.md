# San Diego rose pruning prototype

Pick the rose type, send a photo, and get back the photo with numbered cuts and the month to make them. One request to Claude per photo, no explanations in the answer.

## Rose types

1. Hybrid tea / grandiflora
2. Floribunda / shrub (Knock Out, Flower Carpet, Drift)
3. Heritage (old garden rose)
4. I don't know: Claude picks the most likely of the three in the same request

## Files

- `prune.py`: asks for the rose type, resizes the photo to the size Claude sees it at (so the coordinates line up), calls `claude-opus-5-5` with a JSON answer of cut positions plus when, and draws them.
- `rose_rules.py`: the pruning rules for the three types, with San Diego timing. Have a rosarian review this file.
- `photos/`: test photos from Wikimedia Commons (credits in `photos/CREDITS.md`).
- `out/`: results. `_cuts.png` and `_cuts.json` are from this version; `_plan.*` files are from the first, explanation-heavy version.

## Run

```bash
ant auth login   # or set ANTHROPIC_API_KEY
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python prune.py photos/zephirine_5692.jpg            # asks for the rose type
.venv/bin/python prune.py photos/*.jpg --rose-type unknown     # skip the question
```

## Cost

About 6,000 input and 300–500 output tokens per photo, roughly $0.03 at Opus 5.5 prices. Most of that is the photo itself. `EFFORT` in `prune.py` sets how much Claude thinks before answering; lower is cheaper but may place cuts less carefully.

Requests use the server-side refusal fallback (`fallbacks: "default"`), so a declined request is retried on another model. Delete those two lines in `ask_claude` to turn it off.
