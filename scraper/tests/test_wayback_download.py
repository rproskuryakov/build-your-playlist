from scrapy.http import HtmlResponse, Request

from everynoise.spiders.wayback_download import KINDS, WaybackDownloadSpider

ARTISTS = KINDS["artists"]
AID = "0330f2YRqWi70pEtIpM7Wk"
URL = f"https://everynoise.com/artistprofile.cgi?id={AID}"
FULL = f'<div class=title><a href="spotify:artist:{AID}">X</a></div><div class="albumbox album" id=a>'.encode()
NO_RELEASES = f'<div class=title><a href="spotify:artist:{AID}">X</a></div>'.encode()
SHELL = b"<td class=discocell><div class=title id=title></div>loading..."


class FakeStore:
    def __init__(self):
        self.saved = {}

    def put_html(self, key, body, **metadata):
        self.saved[key] = (body, metadata)
        return len(body)


class FakeStats:
    def __init__(self):
        self.values = {}

    def inc_value(self, key, count=1):
        self.values[key] = self.values.get(key, 0) + count


class FakeCrawler:
    stats = FakeStats()


def spider():
    s = WaybackDownloadSpider(what="artists")
    s.store, s.stored, s.crawler = FakeStore(), set(), FakeCrawler()
    return s


def response(body, ts):
    url = f"https://web.archive.org/web/{ts}id_/{URL}"
    return HtmlResponse(url, body=body, encoding="utf-8", request=Request(url))


def test_quality_tells_full_profiles_from_empty_ones_and_shells():
    assert ARTISTS.quality(FULL) == 2
    assert ARTISTS.quality(NO_RELEASES) == 1
    assert ARTISTS.quality(SHELL) == 0


def test_add_captures_keeps_newest_first_within_the_cutoff_and_dedupes():
    s = spider()
    s.add_captures(ARTISTS, "\n".join([
        f"{URL} 20220101000000 100",
        f"{URL} 20231209000000 300",
        f"{URL.replace('https', 'http')} 20231209000000 300",  # same capture via http
        f"{URL} 20240301000000 50",  # after the cutoff: the browser-rendered page
        f"{URL}&hide=album 20230101000000 10",  # not a plain profile URL
        f"{URL} 20210101000000 90",
        f"{URL} 20200101000000 80",
        f"{URL} 20190101000000 70",
    ]))
    assert [c["timestamp"] for c in s.captures["artists"][AID]] == [
        "20231209000000", "20220101000000", "20210101000000", "20200101000000",
    ]


def test_a_shell_falls_back_to_an_older_capture():
    s = spider()
    candidates = [{"timestamp": "20231209000000", "url": URL}, {"timestamp": "20220101000000", "url": URL}]
    [retry] = list(s.parse_capture(response(SHELL, "20231209000000"), ARTISTS, AID, candidates, None))
    assert "20220101000000id_" in retry.url
    kw = retry.cb_kwargs
    assert list(s.parse_capture(response(FULL, "20220101000000"), ARTISTS, AID, kw["candidates"], kw["weak"])) == []
    body, meta = s.store.saved[ARTISTS.r2_key(AID)]
    assert body == FULL and meta["snapshot"] == "20220101000000"


def test_a_profile_without_releases_is_kept_only_when_nothing_better_exists():
    s = spider()
    candidates = [{"timestamp": "20231209000000", "url": URL}, {"timestamp": "20220101000000", "url": URL}]
    [retry] = list(s.parse_capture(response(NO_RELEASES, "20231209000000"), ARTISTS, AID, candidates, None))
    kw = retry.cb_kwargs
    assert list(s.parse_capture(response(SHELL, "20220101000000"), ARTISTS, AID, kw["candidates"], kw["weak"])) == []
    body, meta = s.store.saved[ARTISTS.r2_key(AID)]
    assert body == NO_RELEASES and meta["snapshot"] == "20231209000000"
