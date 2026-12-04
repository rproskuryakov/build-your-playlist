import re
from collections.abc import Iterator
from typing import ClassVar

import scrapy
from pymongo import MongoClient
from scrapy.spidermiddlewares.httperror import HttpError

from everynoise.failed_pages import FailedPageStore
from everynoise.items import GenrePageItem, GenreTrackItem
from everynoise.parsing import page_genre, parse_genre_page

LIVE_ROOT = "https://everynoise.com/"
# `id_` asks for the page as archived, without the Wayback toolbar or rewritten links;
# a timestamp in the future redirects to the latest capture.
WAYBACK_ROOT = "https://web.archive.org/web/2099id_/"
SNAPSHOT_RE = re.compile(r"web\.archive\.org/web/(\d{14})id_/")
PAGE_RE = re.compile(r"(engenremap-[^/?#]+\.html)")
SOURCES = ("wayback", "live")


class GenreTracksSpider(scrapy.Spider):
    """Collects the artists and example tracks on every everynoise genre page.

    `-a source=wayback` (the default) reads the latest Wayback Machine capture of each
    page; `-a source=live` reads everynoise.com itself. Pages already parsed (by either
    source) are skipped, so run wayback first and live afterwards to fill the gaps.
    `-a retry_failed=1` retries only this source's failed pages; `-a limit=N` stops
    after N genre pages, for a trial run.
    """

    name = "genre_tracks"
    custom_settings: ClassVar[dict] = {
        "AUTOTHROTTLE_ENABLED": True,
        "AUTOTHROTTLE_START_DELAY": 1,
        "AUTOTHROTTLE_TARGET_CONCURRENCY": 1,
        "RETRY_TIMES": 5,
    }

    def __init__(self, *args, source: str = "wayback", retry_failed: str = "", limit: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        if source not in SOURCES:
            raise ValueError(f"source must be one of {SOURCES}, not {source!r}")
        self.source = source
        self.retry_failed = retry_failed.lower() in ("1", "true", "yes")
        self.limit = int(limit) if limit else None
        self.failed = None

    def url_for(self, page: str) -> str:
        live = LIVE_ROOT + page
        return WAYBACK_ROOT + live if self.source == "wayback" else live

    async def start(self):
        self.failed = FailedPageStore.from_settings(self.settings)
        if self.retry_failed:
            prefix = self.url_for("")
            for url in self.failed.pending():
                if url.startswith(prefix) and PAGE_RE.search(url):
                    yield self.page_request(url)
            return
        yield scrapy.Request(self.url_for("engenremap.html"), callback=self.parse_map, errback=self.on_error)

    def done_pages(self) -> set[str]:
        client = MongoClient(self.settings.get("MONGO_URI"))
        try:
            col = client[self.settings.get("MONGO_DB")]["genre_pages"]
            return {d["page"] for d in col.find({}, {"page": 1})}
        finally:
            client.close()

    def page_request(self, url: str) -> scrapy.Request:
        return scrapy.Request(url, callback=self.parse_page, errback=self.on_error, dont_filter=True)

    def on_error(self, failure):
        request = failure.request
        url = request.meta.get("redirect_urls", [request.url])[0]
        status = failure.value.response.status if failure.check(HttpError) else None
        self.failed.record(url, repr(failure.value), status)
        self.logger.warning("Recorded failed page %s (%s)", url, status or failure.type.__name__)

    def parse_map(self, response) -> Iterator[scrapy.Request]:
        done = self.done_pages()
        pages = []
        for href in response.css("div.genre a.navlink::attr(href)").getall():
            if PAGE_RE.fullmatch(href) and href not in done and href not in pages:
                pages.append(href)
        if self.limit is not None:
            pages = pages[: self.limit]
        self.logger.info("%d genre pages to fetch from %s (%d already done)", len(pages), self.source, len(done))
        for page in pages:
            yield self.page_request(self.url_for(page))

    def parse_page(self, response) -> Iterator[scrapy.Item]:
        requested = response.meta.get("redirect_urls", [response.url])[0]
        page = PAGE_RE.search(requested).group(1)
        genre = page_genre(response)
        tracks = parse_genre_page(response)
        if not genre or not tracks:
            self.failed.record(requested, "no genre or tracks parsed", response.status)
            self.logger.warning("No tracks parsed from %s", response.url)
            return
        snapshot = m.group(1) if (m := SNAPSHOT_RE.search(response.url)) else None
        for track in tracks:
            yield GenreTrackItem(genre=genre, source=self.source, snapshot=snapshot, **track)
        yield GenrePageItem(page=page, genre=genre, track_count=len(tracks), source=self.source, snapshot=snapshot)
        # A page that failed on one source is done once either source parses it.
        for url in (requested, LIVE_ROOT + page, WAYBACK_ROOT + LIVE_ROOT + page):
            self.failed.resolve(url)
