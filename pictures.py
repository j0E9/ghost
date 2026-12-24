"""
pictures.py - "what does a pangolin look like?": a few free pictures from Wikimedia Commons, shown in
Ghost, kept in memory, and saved to Pictures, Ghost only when the user clicks Save.

Needs the internet, but no API key and no Claude. Only the search words are sent, to Wikimedia.
"""

import io
import json
import os
import re
import time
import urllib.parse
import urllib.request

import secure
import system

API = "https://commons.wikimedia.org/w/api.php"
AGENT = "Ghost-desktop-assistant/1.0 (picture search)"
MOST, WIDTH = 6, 1280  # pictures per search, and how wide each is fetched
LARGEST = 6 * 1024 * 1024
TIMEOUT = 10


def parse(low):
    """The thing to look up, or None."""
    found = (re.fullmatch(r"what (?:does|do) (?:an? |the )?(.+?) look like", low)
             or re.fullmatch(r"(?:show|find|get|fetch) me (?:some |a few )?(?:a )?(?:pictures?|photos?|images?) of (?:an? |the )?(.+)", low)
             or re.fullmatch(r"(?:show|find) me what (?:an? |the )?(.+?) looks? like", low))
    if not found or re.search(r"\b(?:on my|in my|my |from my|screen|computer|this|that|these|those)\b", found[1]):
        return None  # "pictures of my holiday" are files on this PC; "what does this look like" is the screen
    thing = found[1].strip(" ?.!")
    return thing if 0 < len(thing) <= 80 else None


def _get(url, limit=LARGEST):
    if not url.startswith("https://"):
        raise ValueError("Only secure addresses")
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT, context=secure.context()) as response:
        data = response.read(limit + 1)
        kind = response.headers.get("Content-Type", "")
    if len(data) > limit:
        raise ValueError("Too big")
    return data, kind


def search(thing, check=lambda: None):
    """[{"title", "page", "credit", "data" (JPEG/PNG bytes)}, ...] for up to MOST free pictures of `thing`."""
    query = urllib.parse.urlencode({
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": MOST * 2,
        "gsrsearch": f"{thing} filetype:bitmap", "prop": "imageinfo", "iiprop": "url|extmetadata|mime",
        "iiurlwidth": WIDTH, "iiextmetadatafilter": "Artist|LicenseShortName"})
    for attempt in range(2):
        answer = json.loads(_get(f"{API}?{query}", 2 * 1024 * 1024)[0])
        if "error" not in answer:
            break
        if attempt == 0:
            time.sleep(1.5)  # "too busy" passes quickly
    else:
        raise RuntimeError("The picture library is busy right now. Try again in a minute")
    pages = sorted(answer.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    found = []
    for page in pages:
        check()
        info = (page.get("imageinfo") or [{}])[0]
        url = info.get("thumburl") or ""
        if info.get("mime") not in ("image/jpeg", "image/png", "image/webp") or not url:
            continue
        try:
            picture, kind = _get(url)
        except Exception:
            continue  # one picture that will not come is no reason to show none
        if not kind.startswith("image/"):
            continue
        meta = info.get("extmetadata", {})
        artist = re.sub(r"<[^>]+>", "", meta.get("Artist", {}).get("value", "")).strip()[:60]
        licence = meta.get("LicenseShortName", {}).get("value", "")[:30]
        found.append({"title": re.sub(r"^File:|\.\w+$", "", page.get("title", ""))[:80],
                      "page": info.get("descriptionurl", ""), "data": picture,
                      "credit": ", ".join(x for x in (artist, licence) if x)})
        if len(found) == MOST:
            break
    return found


def save(picture, thing):
    """Save to Pictures, Ghost. Returns the path."""
    from PIL import Image
    folder = os.path.join(system.pictures_folder(), "Ghost")
    os.makedirs(folder, exist_ok=True)
    name = re.sub(r"[^\w -]+", "", thing).strip()[:40] or "picture"
    out = io.BytesIO()
    Image.open(io.BytesIO(picture["data"])).convert("RGB").save(out, "JPEG", quality=92)
    credit = f"{picture.get('title', '')}\n{picture.get('credit', '')}\n{picture.get('page', '')}\n"
    for n in range(1, 10000):
        path = os.path.join(folder, f"{name} {n}.jpg")
        note = path[:-4] + " - credit.txt"
        if os.path.exists(note):
            continue  # left over from a picture that was deleted: never overwrite it
        try:
            with open(path, "xb") as f:  # "x": never over an existing file, even one made a moment ago
                f.write(out.getvalue())
        except FileExistsError:
            continue
        try:
            with open(note, "x", encoding="utf-8") as f:  # free pictures ask for their author to be named
                f.write(credit)
        except FileExistsError:
            pass
        return path
    raise OSError(17, "There are too many pictures with this name already")
