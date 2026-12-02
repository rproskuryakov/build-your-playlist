import re
from collections.abc import Iterator
from typing import ClassVar

import scrapy

from everynoise.items import GenreItem

PLAYX_RE = re.compile(r'playx\("([^"]+)",\s*"([^"]*)"')
EXAMPLE_RE = re.compile(r'^e\.g\. (?P<artist>.*?) "(?P<track>.*)"$')


def _px(style: str, prop: str) -> int | None:
    m = re.search(rf"{prop}:\s*(\d+)px", style)
    return int(m.group(1)) if m else None


class GenresSpider(scrapy.Spider):
    """Parses every genre on the Every Noise at Once genre map."""

    name = "genres"
    start_urls: ClassVar[list[str]] = ["https://everynoise.com/engenremap.html"]

    def parse(self, response) -> Iterator[GenreItem]:
        for div in response.css("div.genre"):
            onclick = div.attrib.get("onclick", "")
            m = PLAYX_RE.search(onclick)
            if not m:
                continue
            style = div.attrib.get("style", "")
            ex = EXAMPLE_RE.match(div.attrib.get("title", ""))
            size = re.search(r"font-size:\s*(\d+)%", style)
            color = re.search(r"color:\s*(#[0-9a-fA-F]{3,6})", style)
            yield GenreItem(
                name=m.group(2),
                spotify_id=m.group(1),
                example_artist=ex["artist"] if ex else None,
                example_track=ex["track"] if ex else None,
                preview_url=div.attrib.get("preview_url"),
                x=_px(style, "left"),
                y=_px(style, "top"),
                font_size_pct=int(size.group(1)) if size else None,
                color=color.group(1) if color else None,
            )
