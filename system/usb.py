"""What a USB device says it can do, and what a monitor calls itself. The same on every system."""

import re

# (class, subclass, protocol) in hex, None for any -> what Ghost calls it. The first match counts.
_CLASSES = [
    (0x03, 0x01, 0x01, "keyboard"), (0x03, 0x01, 0x02, "mouse"), (0x03, None, None, "controls"),
    (0x01, None, None, "sound"), (0x02, 0x02, None, "serial"), (0x02, 0x06, None, "network"),
    (0x02, 0x0c, None, "network"), (0x02, 0x0d, None, "network"), (0x02, 0x0e, None, "network"),
    (0xe0, 0x01, 0x03, "network"), (0xe0, 0x01, 0x01, "bluetooth"), (0x06, None, None, "photos"),
    (0x07, None, None, "printer"), (0x08, None, None, "storage"), (0x0b, None, None, "smart card"),
    (0x0e, None, None, "camera"), (0xff, 0x42, 0x01, "debugging"),
]


def ability(kind, sub, protocol):
    """What one interface of a USB device is for, or None if it does not say."""
    for a, b, c, name in _CLASSES:
        if a == kind and b in (None, sub) and c in (None, protocol):
            return name
    return None


def from_windows(text):
    """The same from a Windows id such as USB\\Class_03&SubClass_01&Prot_01."""
    found = re.search(r"&?Class_([0-9a-f]{2})&SubClass_([0-9a-f]{2})&Prot_([0-9a-f]{2})", text, re.I)
    return ability(*(int(x, 16) for x in found.groups())) if found else None


def monitor(edid):
    """(name, id) from what a monitor tells the computer about itself, or None."""
    if len(edid) < 128 or edid[:8] != b"\0\xff\xff\xff\xff\xff\xff\0":
        return None
    word = edid[8] << 8 | edid[9]
    maker = "".join(chr(64 + (word >> shift & 31)) for shift in (10, 5, 0))
    name = ""
    for at in (54, 72, 90, 108):
        if edid[at:at + 4] == b"\0\0\0\xfc":
            name = edid[at + 5:at + 18].split(b"\n")[0].decode("ascii", "replace").strip()
    number = f"{maker}{edid[11]:02x}{edid[10]:02x}".lower()
    return name or f"Monitor {number}", f"{number}-{edid[12:16].hex()}"


def device(key, how, name="", maker="", does=(), **more):
    """How every system describes one connected thing. See devices.py for what the parts mean."""
    return {"key": key, "how": how, "name": name or "", "maker": maker or "", "does": sorted(set(filter(None, does))),
            "id": "", "ports": [], "nodes": [], **more}
