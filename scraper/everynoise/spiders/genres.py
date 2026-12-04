from collections.abc import Iterator
from typing import ClassVar

import scrapy
from scrapy.spidermiddlewares.httperror import HttpError

from everynoise.failed_pages import FailedPageStore
from everynoise.items import GenreItem
from everynoise.parsing import parse_entry


class GenresSpider(scrapy.Spider):
    """Parses every genre on the Every Noise at Once genre map.

    Pages that error are recorded in MongoDB (`failed_pages`). Run with
    `-a retry_failed=1` to crawl only those pages again.
    """

    name = "genres"
    start_urls: ClassVar[list[str]] = ["https://everynoise.com/engenremap.html"]

    def __init__(self, *args, retry_failed: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self.retry_failed = retry_failed.lower() in ("1", "true", "yes")
        self.failed = None

    async def start(self):
        self.failed = FailedPageStore.from_settings(self.settings)
        urls = self.failed.pending() if self.retry_failed else self.start_urls
        for url in urls:
            yield scrapy.Request(url, errback=self.on_error, dont_filter=True)

    def on_error(self, failure):
        request = failure.request
        status = failure.value.response.status if failure.check(HttpError) else None
        self.failed.record(request.url, repr(failure.value), status)
        self.logger.warning("Recorded failed page %s (%s)", request.url, status or failure.type.__name__)

    def parse(self, response) -> Iterator[GenreItem]:
        self.failed.resolve(response.url)
        for div in response.css("div.genre"):
            entry = parse_entry(div)
            if not entry:
                continue
            yield GenreItem(
                name=entry["label"],
                spotify_id=entry["track_spotify_id"],
                example_artist=entry["example_artist"],
                example_track=entry["example_track"],
                preview_url=entry["preview_url"],
                x=entry["x"],
                y=entry["y"],
                font_size_pct=entry["font_size_pct"],
                color=entry["color"],
            )
