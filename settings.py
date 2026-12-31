"""
settings.py - what the user can change, and where it is kept.

Ordinary choices go into a small settings.json in the user's own settings folder. The Claude API key never
does: it goes into the computer's password store (Windows Credential Manager, the macOS Keychain, or the
Secret Service on Linux), or is not saved at all.
"""

import json
import os
import tempfile

import system

DEFAULTS = {
    "model": "claude-opus-5-5",
    "effort": "medium",
    "steps": 40,
    "mic": True,      # listen for "Hey Ghost" from the start
    "talk": "asked",  # out loud: asked (only when asked out loud), always or never
    "voice": "",      # one of system.voices(), or "" for the usual one
    "speed": 1.0,
    "remember": True,
    "blender": "",
    "name": "Ghost",  # what Ghost answers to: "Hey Ghost", "Ghost, ..."
    "devices": True,  # tell the user about newly connected devices
    "awake": 60,      # seconds of quiet before Ghost stops listening without its name
}
# Every model here can use the computer; that is the reason for the list.
MODELS = {
    "claude-opus-5-6": ("Opus 5.6", "The newest Opus. Anthropic keeps requests for 30 days"),
    "claude-opus-5-5": ("Opus 5.5", "Careful and capable. The usual choice"),
    "claude-sonnet-5-6": ("Sonnet 5.6", "Faster, at half the price of Opus"),
    "claude-haiku-5-5": ("Haiku 5.5", "Fastest and cheapest, for simple jobs. It slips up more often"),
}
CHOICES = {
    "model": tuple(MODELS),
    "effort": ("low", "medium", "high"),
    "steps": (20, 40, 80),
    "talk": ("asked", "always", "never"),
    "speed": (0.8, 1.0, 1.3),
    "awake": (20, 60, 180, 600),
}
SERVICE, ACCOUNT = "Ghost", "Claude API key"
STORE = {"Windows": "Windows Credential Manager", "macOS": "your Keychain"}.get(system.OS, "your system's keyring")

_values = dict(DEFAULTS)


def path():
    """GHOST_SETTINGS names another file, for tests."""
    return os.environ.get("GHOST_SETTINGS") or os.path.join(system.settings_folder(), "settings.json")


def _fits(name, value):
    if name not in DEFAULTS or type(value) is not type(DEFAULTS[name]):
        return False
    return value in CHOICES[name] if name in CHOICES else True


def load():
    """Read the file. Anything missing, unknown or damaged falls back to the usual value."""
    _values.clear()
    _values.update(DEFAULTS)
    try:
        with open(path(), encoding="utf-8") as f:
            found = json.load(f)
    except (OSError, ValueError):
        return
    if isinstance(found, dict):
        _values.update({k: v for k, v in found.items() if _fits(k, v)})


def get(name):
    return _values[name]


def change(name, value):
    """Use this value from now on, and save it."""
    if not _fits(name, value):
        raise ValueError(f"{value!r} is not a choice for {name}")
    _values[name] = value
    _save()


def reset():
    """Everything back to how it came. The API key stays."""
    _values.update(DEFAULTS)
    _save()


def _save():
    target = path()
    folder = os.path.dirname(target)
    os.makedirs(folder, exist_ok=True)
    # Written next to it and swapped in, so that a crash cannot leave half a file.
    handle, temporary = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            json.dump(_values, f, indent=2)
        os.replace(temporary, target)
    except BaseException:
        os.unlink(temporary)
        raise


# ---- The API key ---------------------------------------------------------
def _store():
    """The password store of this computer. Never one that would write the key into a plain file."""
    import keyring
    found = keyring.get_keyring()
    for part in getattr(found, "backends", None) or [found]:
        if not type(part).__module__.startswith("keyring.backends.") or part.priority <= 0:
            raise OSError("This computer has no password store I can use. Set ANTHROPIC_API_KEY instead")
    return found


def key():
    """The saved API key, or None. May wait for the user to unlock the password store."""
    try:
        return _store().get_password(SERVICE, ACCOUNT) or None
    except Exception as e:
        print("No saved API key:", type(e).__name__)
        return None


def save_key(value):
    _store().set_password(SERVICE, ACCOUNT, value)


def remove_key():
    _store().delete_password(SERVICE, ACCOUNT)


def client(value=None, **options):
    """A Claude client with this key, else the saved one, else whatever the environment offers."""
    import anthropic
    value = value or key()
    return anthropic.Anthropic(api_key=value, **options) if value else anthropic.Anthropic(**options)


def sign_in():
    """How Ghost signs in to Claude: "key" (saved here), "elsewhere" (environment or `ant auth login`) or None."""
    if key():
        return "key"
    try:
        found = client()
        return "elsewhere" if found.api_key or found.auth_token or found.credentials else None
    except Exception:
        return None


def check_key(value):
    """Try the key without using any credit. Returns (may it be saved, what to tell the user)."""
    import anthropic
    try:
        client(value, timeout=15, max_retries=1).models.list(limit=1)
    except anthropic.APIConnectionError:
        return True, "Saved, but I couldn't reach Claude to check it"
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        return False, "Claude didn't accept this key. Copy it again, all of it"
    except anthropic.APIStatusError as e:
        return True, f"Saved, but Claude answered with error {e.status_code} when I checked it"
    except Exception:  # such as characters that cannot be in a key
        return False, "That doesn't look like an API key"
    return True, "Saved. The key works"


def home_connection():
    """Keep the Home Assistant token out of settings.json and tool arguments."""
    return (os.getenv("GHOST_HOME_URL", "").strip(), os.getenv("GHOST_HOME_TOKEN", "").strip())
