"""Build UTF-8 playlists from local audio in the user's Music folder."""

from pathlib import Path
import re
import tempfile
from functools import lru_cache

import files
import system

_CREATE = re.compile(r"(?:make|create) (?:a )?playlist (?:of|from|for) (.+)")
_PLAY = re.compile(r"play (?:music by |songs by |the album |the artist )?(.+)")


@lru_cache(maxsize=1)
def playback_folder():
    """Keep players' temporary queues available until Ghost exits."""
    return tempfile.TemporaryDirectory(prefix="Ghost-playback-", ignore_cleanup_errors=True)


def parse(low):
    if _CREATE.fullmatch(low) or low == "play my music":
        return low
    if not _PLAY.fullmatch(low):
        return None
    if re.match(r"play (?:some |(?:the |this |my |a )?(?:song|track|movie|film|video|playlist|file|music)\b(?! by )|"
                r"pause\b|a game\b)", low):
        return None
    if re.search(r"\b(?:then|on youtube|on spotify|online|and open|and tell|and type)\b", low):
        return None
    return low


def words(text):
    return re.findall(r"[^\W_]+", text.casefold())


def run(query, kinds, check):
    create = _CREATE.fullmatch(query)
    name = (create or _PLAY.fullmatch(query))[1]
    root = Path(system.user_folders().get("Music") or Path.home() / "Music").resolve()
    if not root.is_dir():
        return "I couldn't find your Music folder"
    terms = [] if name == "my music" else words(name)
    if not terms and name != "my music":
        return "Give me an artist or album name"
    paths, complete = files.find_paths("*", str(root), check, 10, kinds)
    tracks = []
    for raw in paths:
        check()
        path = Path(raw)
        if any(c in raw for c in "\r\n") or not path.is_file():
            continue
        real = path.resolve()
        if not files.inside(str(real), str(root)) or real.suffix.lower() not in kinds:
            continue
        parts = words(str(path.relative_to(root).with_suffix("")))
        if all(term in parts for term in terms):
            tracks.append(str(real))
    if not tracks:
        if not complete:
            return "Music search timed out without a match"
        return "No matching tracks in Music" if create or not terms else None
    tracks = sorted(set(tracks), key=str.casefold)
    check()
    prefix = "Ghost-" + "-".join(terms)[:48] + "-"
    # Never overwrite a playlist or launch one supplied by another program.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".m3u8", prefix=prefix,
                                     dir=root if create else playback_folder().name, delete=False) as out:
        out.write("#EXTM3U\n" + "\n".join(tracks) + "\n")
    count = f"{len(tracks)} track{'s' if len(tracks) != 1 else ''}"
    if not complete:
        count += " (search timed out)"
    if create:
        return f"Saved {Path(out.name).name} in Music with {count}"
    check()
    system.open_path(out.name)
    return f"Opened {count} in your playlist player"
