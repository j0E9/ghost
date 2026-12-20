# Ghost

**An invisible AI assistant that lives on your Windows desktop.**

Ghost has no app window and no interface. It runs quietly in the background, docked
to your desktop. You tell it what you want, by typing or by voice, and it sees your
screen and acts on it directly, on top of whatever apps you have open.

## What Ghost can do today

- **Draw on your screen.** "Draw a cat", "circle the close button", "point at the search
  bar and write 'click here'". Ghost takes a screenshot, works out where things are, and
  sketches the answer stroke by stroke on a transparent, click-through overlay.
- **Let you draw too.** A built-in pen for drawing over anything with the mouse.

## Where it's going

Ghost is meant to become a full desktop controller: an assistant you just talk to,
which understands what's on screen and does things for you (open apps, click, type,
explain, guide), without ever opening an interface of its own.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Ghost uses Claude. Give it API credentials with `ant auth login`, or set `ANTHROPIC_API_KEY`.

## Run

```powershell
.\.venv\Scripts\python.exe ghost.py          # start Ghost
.\.venv\Scripts\python.exe ghost.py --demo   # sample drawing, no API call
```

## Hotkeys

| Keys | Action |
|---|---|
| Ctrl+Alt+A | Talk to Ghost (type, or press Win+H to speak) |
| Ctrl+Alt+D | Pen mode: draw with the mouse (1–7 colours, +/- size, Esc to exit) |
| Ctrl+Alt+Z | Undo |
| Ctrl+Alt+C | Clear the screen |
| Ctrl+Alt+Q | Quit Ghost |

## Files

- `ghost.py`: the assistant (talks to Claude, acts on your screen).
- `screen_draw.py`: the invisible overlay layer Ghost draws on.

## Notes

- Each request sends a screenshot of all your monitors to the Claude API.
- Can't draw over fullscreen-exclusive games or admin windows (unless run as admin).
- Windows only.
