import json
import re
from dataclasses import dataclass
from typing import ClassVar

import scrapy
from scrapy import signals
from scrapy.exceptions import DontCloseSpider

from everynoise.r2 import R2Store

WAYBACK = "https://web.archive.org/web/"
CDX = "https://web.archive.org/cdx/search/cdx"
SNAPSHOT_RE = re.compile(r"web\.archive\.org/web/(\d{14})id_/")
PREFIX = "everynoise/wayback/"
INDEX_PREFIX = PREFIX + "index/"
CDX_RETRIES = 10  # the CDX server often answers 503 or a "Temporarily Offline" page
TRUE = ("1", "true", "yes")


@dataclass(frozen=True)
class Kind:
    name: str
    url_prefix: str  # what to ask the CDX index for
    key_re: re.Pattern  # pulls the page name out of an archived URL; no match = skip
    until: str | None  # latest capture timestamp to accept
    marker: bytes  # a saved page must contain this
    r2_prefix: str

    def r2_key(self, name: str) -> str:
        return f"{self.r2_prefix}{name}.gz"

    @property
    def raw_index_prefix(self) -> str:
        return f"{INDEX_PREFIX}{self.name}/cdx/"

    @property
    def chosen_key(self) -> str:
        return f"{INDEX_PREFIX}{self.name}/chosen.jsonl.gz"


KINDS = {
    # The genre map (`engenremap.html`) and every genre page. The site froze at the end
    # of 2023, so the newest good capture of each is used.
    "genres": Kind(
        name="genres",
        url_prefix="everynoise.com/engenremap",
        key_re=re.compile(r"everynoise\.com(?::\d+)?/(engenremap(?:-[^/?#]+)?\.html)$"),
        until=None,
        marker=b"Every Noise at Once",
        r2_prefix=PREFIX + "genre_pages/",
    ),
    # Artist profiles with the discography. From 2024 the page was rendered in the
    # browser from the Spotify API, so later captures hold no tracks. Only the plain
    # `?id=<artist id>` URL is used, not variants such as `&hide=album`.
    "artists": Kind(
        name="artists",
        url_prefix="everynoise.com/artistprofile.cgi",
        key_re=re.compile(r"/artistprofile\.cgi\?id=([0-9A-Za-z]{22})$"),
        until="20231231235959",
        marker=b"discocell",
        r2_prefix=PREFIX + "artist_profiles/",
    ),
}


class WaybackDownloadSpider(scrapy.Spider):
    """Copies everynoise pages from the Wayback Machine into R2, in two steps.

    1. Index: read the Wayback CDX index of captures, keep the newest capture with
       status 200 per page (artist profiles: up to the end of 2023), and save to R2
       `everynoise/wayback/index/<kind>/chosen.jsonl.gz` (one line per page) plus the
       raw index pages under `index/<kind>/cdx/`. `-a index_only=1` stops here.
    2. Download: fetch each chosen capture and store it gzipped under
       `everynoise/wayback/<genre_pages|artist_profiles>/`, with the capture timestamp
       and URL as object metadata.

    A run reuses the index already in R2 (`-a refresh_index=1` reads it again) and skips
    pages already stored, so it can be interrupted and resumed.
    `-a what=genres|artists|all` (default all); `-a limit=N` caps downloads per kind.
    """

    name = "wayback_download"
    custom_settings: ClassVar[dict] = {
        "ITEM_PIPELINES": {},
        "ROBOTSTXT_OBEY": False,  # web.archive.org has no robots.txt (404)
        "AUTOTHROTTLE_ENABLED": True,
        "AUTOTHROTTLE_START_DELAY": 1,
        # Index pages take about a minute each, so a few requests run at once;
        # AutoThrottle backs off when the archive slows down.
        "CONCURRENT_REQUESTS_PER_DOMAIN": 4,
        "AUTOTHROTTLE_TARGET_CONCURRENCY": 3,
        "RETRY_TIMES": 5,
        "RETRY_HTTP_CODES": [429, 500, 502, 503, 504, 520, 522, 524, 408],
    }

    def __init__(
        self,
        *args,
        what: str = "all",
        limit: str = "",
        index_only: str = "",
        refresh_index: str = "",
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        if what != "all" and what not in KINDS:
            raise ValueError(f"what must be 'all' or one of {tuple(KINDS)}, not {what!r}")
        self.kinds = list(KINDS.values()) if what == "all" else [KINDS[what]]
        self.limit = int(limit) if limit else None
        self.index_only = index_only.lower() in TRUE
        self.refresh_index = refresh_index.lower() in TRUE
        # kind name -> page name -> {"timestamp", "url", "length"}, newest accepted capture
        self.captures: dict[str, dict[str, dict]] = {k.name: {} for k in self.kinds}
        self.indexing: list[Kind] = []
        self.cdx_pending = 0  # page-count requests, then index pages
        self.scheduled = False

    @classmethod
    def from_crawler(cls, crawler, *args, **kwargs):
        spider = super().from_crawler(crawler, *args, **kwargs)
        crawler.signals.connect(spider.on_idle, signal=signals.spider_idle)
        return spider

    async def start(self):
        self.store = R2Store.from_env()
        self.stored = self.store.keys(PREFIX)
        self.logger.info("%d objects already in R2 under %s", len(self.stored), PREFIX)
        for kind in self.kinds:
            if kind.chosen_key in self.stored and not self.refresh_index:
                self.captures[kind.name] = self.load_chosen(kind)
                self.logger.info("%s: index loaded from R2, %d pages", kind.name, len(self.captures[kind.name]))
                continue
            self.indexing.append(kind)
            self.cdx_pending += 1
            # The page count must be asked for without fl/filter/to, or the answer is "- -".
            yield self.cdx_request(
                f"{CDX}?url={kind.url_prefix}&matchType=prefix&showNumPages=true",
                self.parse_page_count,
                kind,
            )

    # --- step 1: the CDX index -----------------------------------------------------

    def cdx_request(self, url: str, callback, kind: Kind, **kwargs) -> scrapy.Request:
        return scrapy.Request(
            url,
            callback=callback,
            errback=self.on_cdx_error,
            cb_kwargs={"kind": kind, **kwargs},
            meta={"max_retry_times": CDX_RETRIES},
            dont_filter=True,
        )

    def cdx_page_request(self, kind: Kind, page: int) -> scrapy.Request:
        query = f"url={kind.url_prefix}&matchType=prefix&fl=original,timestamp,length&filter=statuscode:200"
        if kind.until:
            query += f"&to={kind.until}"
        return self.cdx_request(f"{CDX}?{query}&page={page}", self.parse_cdx, kind, page=page)

    def parse_page_count(self, response, kind: Kind):
        text = response.text.strip()
        if not text.isdigit():
            yield from self.retry_cdx(response.request, f"page count was {text[:40]!r}")
            return
        self.logger.info("%s: %s CDX index pages", kind.name, text)
        self.cdx_pending += int(text) - 1
        for page in range(int(text)):
            yield self.cdx_page_request(kind, page)

    def parse_cdx(self, response, kind: Kind, page: int):
        if response.text.lstrip().startswith("<"):  # an HTML error page, not index lines
            yield from self.retry_cdx(response.request, "HTML instead of index lines")
            return
        self.store.put_bytes(f"{kind.raw_index_prefix}page-{page:05d}.txt.gz", response.body, "text/plain")
        best = self.captures[kind.name]
        for line in response.text.splitlines():
            parts = line.split(" ")
            if len(parts) != 3:
                continue
            url, ts, length = parts
            m = kind.key_re.search(url)
            if not m or (kind.until and ts > kind.until):
                continue
            name = m.group(1)
            if name not in best or ts > best[name]["timestamp"]:
                best[name] = {"timestamp": ts, "url": url, "length": int(length) if length.isdigit() else None}
        self.cdx_pending -= 1
        self.crawler.stats.inc_value(f"wayback/{kind.name}/cdx_pages")

    def retry_cdx(self, request: scrapy.Request, why: str):
        attempt = request.meta.get("cdx_attempt", 1)
        if attempt <= CDX_RETRIES:
            self.logger.warning("CDX request failed (%s), retry %d: %s", why, attempt, request.url)
            yield request.replace(meta={**request.meta, "cdx_attempt": attempt + 1})
        else:
            self.logger.error("CDX request failed for good (%s): %s", why, request.url)
            self.crawler.stats.inc_value("wayback/cdx_failed")
            self.cdx_pending -= 1

    def on_cdx_error(self, failure):
        for request in self.retry_cdx(failure.request, repr(failure.value)):
            self.crawler.engine.crawl(request)

    def save_chosen(self, kind: Kind) -> None:
        chosen = self.captures[kind.name]
        lines = "".join(json.dumps({"name": n, **c}) + "\n" for n, c in sorted(chosen.items()))
        self.store.put_bytes(kind.chosen_key, lines.encode(), "application/x-ndjson")
        archived = sum(c["length"] or 0 for c in chosen.values())
        self.logger.info(
            "%s: index saved to R2, %d pages, %.2f GB as archived (compressed)",
            kind.name,
            len(chosen),
            archived / 1e9,
        )

    def load_chosen(self, kind: Kind) -> dict[str, dict]:
        data = self.store.get_bytes(kind.chosen_key)
        out = {}
        for line in data.decode().splitlines():
            row = json.loads(line)
            out[row.pop("name")] = row
        return out

    # --- step 2: downloads ---------------------------------------------------------

    def on_idle(self, spider):
        """Once the index is complete, save it and download each page's chosen capture."""
        if self.scheduled or self.cdx_pending > 0:
            return
        self.scheduled = True
        if self.crawler.stats.get_value("wayback/cdx_failed"):
            self.logger.error("Some index pages failed for good; the index is not saved. Run again.")
            return
        for kind in self.indexing:
            self.save_chosen(kind)
        if self.index_only:
            return
        total = 0
        for kind in self.kinds:
            chosen = self.captures[kind.name]
            todo = [(n, c) for n, c in sorted(chosen.items()) if kind.r2_key(n) not in self.stored]
            if self.limit is not None:
                todo = todo[: self.limit]
            self.logger.info("%s: %d pages with a usable capture, %d to download", kind.name, len(chosen), len(todo))
            for name, capture in todo:
                self.crawler.engine.crawl(
                    scrapy.Request(
                        f"{WAYBACK}{capture['timestamp']}id_/{capture['url']}",
                        callback=self.parse_capture,
                        errback=self.on_error,
                        cb_kwargs={"kind": kind, "name": name},
                    )
                )
            total += len(todo)
        if total:
            raise DontCloseSpider

    def parse_capture(self, response, kind: Kind, name: str):
        if kind.marker not in response.body:
            self.crawler.stats.inc_value(f"wayback/{kind.name}/rejected")
            self.logger.warning("Not saved, page lacks %r: %s", kind.marker, response.url)
            return
        snapshot = m.group(1) if (m := SNAPSHOT_RE.search(response.url)) else None
        key = kind.r2_key(name)
        size = self.store.put_html(key, response.body, snapshot=snapshot, source=response.url)
        self.stored.add(key)
        stats = self.crawler.stats
        stats.inc_value(f"wayback/{kind.name}/saved")
        stats.inc_value(f"wayback/{kind.name}/raw_bytes", len(response.body))
        stats.inc_value(f"wayback/{kind.name}/stored_bytes", size)

    def on_error(self, failure):
        self.crawler.stats.inc_value("wayback/failed")
        self.logger.warning("Failed %s: %r", failure.request.url, failure.value)
