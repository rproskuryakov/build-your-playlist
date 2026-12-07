"""Keys that match a Million Song Dataset track to a catalog track by artist and title.

MSD and Spotify spell the same song differently: accents, case, a leading "The",
"&" for "and", and version notes such as "(Remastered 2009)", " - Live" or "feat. X".
Both sides go through `song_key`, and tracks with equal keys are taken to be one song.
"""

import re
import unicodedata

# A bracketed note, a " - " suffix, or a featured artist, anywhere after the title proper.
VERSION_NOTE = re.compile(r"\s*[\(\[][^)\]]*[\)\]]|\s+-\s+.*$|\s+(?:feat\.?|ft\.?|featuring)\s+.*$", re.IGNORECASE)


def normalize(text: str) -> str:
    """Lowercase words without accents or punctuation, and without a leading "the"."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = re.sub(r"^the\s+", "", text.replace("&", " and "))
    return re.sub(r"\W+", " ", text).strip()


def title_key(title: str) -> str:
    """The title without version notes; the whole title when the notes are all there is."""
    return normalize(VERSION_NOTE.sub("", title)) or normalize(title)


def song_key(artist: str, title: str) -> tuple[str, str]:
    return normalize(artist), title_key(title)
