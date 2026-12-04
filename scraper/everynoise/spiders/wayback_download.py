import json
import re
from dataclasses import dataclass
from typing import ClassVar

import scrapy
from scrapy import signals
from scrapy.exceptions import DontCloseSpider

from everynoise.priority import load_priority
from everynoise.r2 import R2Store

WAYBACK = "https://web.archive.org/web/"
CDX = "https://web.archive.org/cdx/search/cdx"
SNAPSHOT_RE = re.compile(r"web\.archive\.org/web/(\d{14})id_/")
PREFIX = "everynoise/wayback/"
INDEX_PREFIX = PREFIX + "index/"
CDX_RETRIES = 10  # the CDX server often answers 503 or a "Temporarily Offline" page
CANDIDATES = 4  # captures kept per page, newest first: the chosen one plus fallbacks
TRUE = ("1", "true", "yes")


@dataclass(frozen=True)
class Kind:
    name: str
    url_prefix: str  # what to ask the CDX index for
    key_re: re.Pattern  # pulls the page name out of an archived URL; no match = skip
    until: str | None  # latest capture timestamp to accept
    marker: bytes  # a capture without this is unusable; the next older one is tried
    # A capture without this is usable but poor (e.g. a profile with no releases): older
    # captures are tried first, and it is kept only if none is better.
    weak_unless: bytes | None
    r2_prefix: str

    def quality(self, body: bytes) -> int:
        """2 good, 1 weak, 0 unusable."""
        if self.marker not in body:
            return 0
        return 1 if self.weak_unless and self.weak_unless not in body else 2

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
        weak_unless=None,
        r2_prefix=PREFIX + "genre_pages/",
    ),
    # Artist profiles with the discography. From 2024 the page was rendered in the
    # browser from the Spotify API, so later captures hold no tracks; about 1% of
    # earlier captures are that browser-rendered shell too, and a few list no releases
    # at all. Only the plain `?id=<artist id>` URL is used, not `&hide=album` etc.
    "artists": Kind(
        name="artists",
        url_prefix="everynoise.com/artistprofile.cgi",
        key_re=re.compile(r"/artistprofile\.cgi\?id=([0-9A-Za-z]{22})$"),
        until="20231231235959",
        marker=b'<div class=title><a href="spotify:artist:',  # server-rendered, not the shell
        weak_unless=b'class="albumbox',
        r2_prefix=PREFIX + "artist_profiles/",
    ),
}


class WaybackDownloadSpider(scrapy.Spider):
    """Copies everynoise pages from the Wayback Machine into R2, in two steps.

    1. Index: read the Wayback CDX index of captures, keep the newest few captures with
       status 200 per page (artist profiles: up to the end of 2023), and save to R2
       `everynoise/wayback/index/<kind>/chosen.jsonl.gz` (one line per page, newest
       capture first, older ones under "older") plus the raw index pages under
       `index/<kind>/cdx/`. `-a index_only=1` stops here.
    2. Download: fetch each page's newest capture; if it is unusable or poor (see
       `Kind.quality`), try the older ones. Store the best gzipped under
       `everynoise/wayback/<genre_pages|artist_profiles>/`, with the capture timestamp
       and URL as object metadata.

    A run reuses the index already in R2 and skips pages already stored, so it can be
    interrupted and resumed. `-a refresh_index=archive` reads the index from the
    Wayback Machine again; `-a refresh_index=r2` rebuilds it from the raw index pages
    already in R2, without asking the archive.
    `-a what=genres|artists|all` (default all); `-a limit=N` caps downloads per kind.
    `-a order=priority` downloads artists in the order ranked by `everynoise.priority`
    (most genre pages first), then any unranked ones.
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
        order: str = "",
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        if what != "all" and what not in KINDS:
            raise ValueError(f"what must be 'all' or one of {tuple(KINDS)}, not {what!r}")
        self.kinds = list(KINDS.values()) if what == "all" else [KINDS[what]]
        self.limit = int(limit) if limit else None
        self.index_only = index_only.lower() in TRUE
        if refresh_index not in ("", "archive", "r2"):
            raise ValueError(f"refresh_index must be 'archive' or 'r2', not {refresh_index!r}")
        self.refresh_index = refresh_index
        if order not in ("", "priority"):
            raise ValueError(f"order must be 'priority', not {order!r}")
        self.order = order
        # kind name -> page name -> captures {"timestamp", "url", "length"}, newest first
        self.captures: dict[str, dict[str, list[dict]]] = {k.name: {} for k in self.kinds}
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
            if self.refresh_index == "r2":
                raw = sorted(k for k in self.stored if k.startswith(kind.raw_index_prefix))
                for key in raw:
                    self.add_captures(kind, self.store.get_bytes(key).decode())
                self.logger.info("%s: index rebuilt from %d raw pages in R2", kind.name, len(raw))
                continue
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
        self.add_captures(kind, response.text)
        self.cdx_pending -= 1
        self.crawler.stats.inc_value(f"wayback/{kind.name}/cdx_pages")

    def add_captures(self, kind: Kind, index_text: str) -> None:
        """Merge CDX lines (`original timestamp length`) into the newest-first candidates."""
        pages = self.captures[kind.name]
        for line in index_text.splitlines():
            parts = line.split(" ")
            if len(parts) != 3:
                continue
            url, ts, length = parts
            m = kind.key_re.search(url)
            if not m or (kind.until and ts > kind.until):
                continue
            found = pages.setdefault(m.group(1), [])
            if any(c["timestamp"] == ts for c in found):  # the same capture via http and https
                continue
            found.append({"timestamp": ts, "url": url, "length": int(length) if length.isdigit() else None})
            found.sort(key=lambda c: c["timestamp"], reverse=True)
            del found[CANDIDATES:]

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
        lines = "".join(
            json.dumps({"name": n, **found[0], "older": found[1:]}) + "\n" for n, found in sorted(chosen.items())
        )
        self.store.put_bytes(kind.chosen_key, lines.encode(), "application/x-ndjson")
        archived = sum(found[0]["length"] or 0 for found in chosen.values())
        self.logger.info(
            "%s: index saved to R2, %d pages, %.2f GB as archived (compressed)",
            kind.name,
            len(chosen),
            archived / 1e9,
        )

    def load_chosen(self, kind: Kind) -> dict[str, list[dict]]:
        out = {}
        for line in self.store.get_bytes(kind.chosen_key).decode().splitlines():
            row = json.loads(line)
            name, older = row.pop("name"), row.pop("older", [])
            out[name] = [row, *older]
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
            if self.order == "priority" and kind.name == "artists":
                position = {name: i for i, name in enumerate(load_priority(self.store))}
                todo.sort(key=lambda item: position.get(item[0], len(position)))
            if self.limit is not None:
                todo = todo[: self.limit]
            self.logger.info("%s: %d pages with a usable capture, %d to download", kind.name, len(chosen), len(todo))
            for name, found in todo:
                self.crawler.engine.crawl(self.capture_request(kind, name, found))
            total += len(todo)
        if total:
            raise DontCloseSpider

    def capture_request(self, kind: Kind, name: str, candidates: list[dict], weak: dict | None = None):
        capture = candidates[0]
        return scrapy.Request(
            f"{WAYBACK}{capture['timestamp']}id_/{capture['url']}",
            callback=self.parse_capture,
            errback=self.on_capture_error,
            cb_kwargs={"kind": kind, "name": name, "candidates": candidates, "weak": weak},
        )

    def parse_capture(self, response, kind: Kind, name: str, candidates: list[dict], weak: dict | None):
        quality = kind.quality(response.body)
        if quality == 2:
            self.save(kind, name, response.body, response.url)
            return
        stats = self.crawler.stats
        stats.inc_value(f"wayback/{kind.name}/{'weak' if quality else 'unusable'}_captures")
        if quality == 1 and weak is None:
            weak = {"body": response.body, "url": response.url}
        yield from self.next_candidate(kind, name, candidates, weak)

    def on_capture_error(self, failure):
        self.crawler.stats.inc_value("wayback/failed")
        self.logger.warning("Failed %s: %r", failure.request.url, failure.value)
        kw = failure.request.cb_kwargs
        for request in self.next_candidate(kw["kind"], kw["name"], kw["candidates"], kw["weak"]):
            self.crawler.engine.crawl(request)

    def next_candidate(self, kind: Kind, name: str, candidates: list[dict], weak: dict | None):
        """Try the next older capture, or settle for the best one seen."""
        if len(candidates) > 1:
            yield self.capture_request(kind, name, candidates[1:], weak)
        elif weak:
            self.save(kind, name, weak["body"], weak["url"])
            self.crawler.stats.inc_value(f"wayback/{kind.name}/saved_weak")
        else:
            self.crawler.stats.inc_value(f"wayback/{kind.name}/no_usable_capture")
            self.logger.warning("No usable capture of %s %s", kind.name, name)

    def save(self, kind: Kind, name: str, body: bytes, url: str) -> None:
        snapshot = m.group(1) if (m := SNAPSHOT_RE.search(url)) else None
        key = kind.r2_key(name)
        size = self.store.put_html(key, body, snapshot=snapshot, source=url)
        self.stored.add(key)
        stats = self.crawler.stats
        stats.inc_value(f"wayback/{kind.name}/saved")
        stats.inc_value(f"wayback/{kind.name}/raw_bytes", len(body))
        stats.inc_value(f"wayback/{kind.name}/stored_bytes", size)
