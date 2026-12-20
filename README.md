# AI Screen Draw

Draw on top of your Windows screen with no canvas window — or tell an AI what to
draw and watch it sketch it over whatever apps are open.

- **`screen_draw.py`** — draw yourself with the mouse on a transparent, click-through overlay.
- **`ai_draw.py`** — press `Ctrl+Alt+A`, type (or press `Win+H` and *say*) what to draw,
  e.g. "draw a cat" or "circle the close button". Claude looks at a screenshot of your screen
  and draws the answer stroke by stroke.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`ai_draw.py` needs Claude API credentials: run `ant auth login`, or set `ANTHROPIC_API_KEY`.

## Run

```powershell
.\.venv\Scripts\python.exe ai_draw.py          # AI drawing (+ manual drawing)
.\.venv\Scripts\python.exe ai_draw.py --demo   # sample drawing, no API call
python screen_draw.py                          # manual drawing only, no installs needed
```

## Hotkeys

| Keys | Action |
|---|---|
| Ctrl+Alt+A | Ask the AI to draw |
| Ctrl+Alt+D | Toggle mouse drawing (1–7 colours, +/- size, Esc to exit) |
| Ctrl+Alt+Z | Undo |
| Ctrl+Alt+C | Clear |
| Ctrl+Alt+Q | Quit |

## Notes

- Each AI request sends a screenshot of all your monitors to the Claude API.
- Can't draw over fullscreen-exclusive games or admin windows (unless run as admin).
- Windows only.
