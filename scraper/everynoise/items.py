import scrapy


class GenreItem(scrapy.Item):
    name = scrapy.Field()
    spotify_id = scrapy.Field()  # id of the genre's seed playlist/artist as embedded in the page
    example_artist = scrapy.Field()
    example_track = scrapy.Field()
    preview_url = scrapy.Field()
    # Position/size on the map, a rough proxy for sonic similarity and popularity.
    x = scrapy.Field()
    y = scrapy.Field()
    font_size_pct = scrapy.Field()
    color = scrapy.Field()


class GenreTrackItem(scrapy.Item):
    """One artist's example track on a genre page; a track can appear in several genres."""

    genre = scrapy.Field()
    spotify_id = scrapy.Field()  # Spotify track id
    title = scrapy.Field()
    artist = scrapy.Field()
    artist_spotify_id = scrapy.Field()
    preview_url = scrapy.Field()
    rank = scrapy.Field()  # 1-based position on the page, which lists artists most popular first
    x = scrapy.Field()
    y = scrapy.Field()
    font_size_pct = scrapy.Field()
    color = scrapy.Field()
    source = scrapy.Field()  # "wayback" or "live"
    snapshot = scrapy.Field()  # Wayback timestamp (YYYYMMDDhhmmss), None for live pages


class GenrePageItem(scrapy.Item):
    """A genre page that was parsed, so later runs can skip it."""

    page = scrapy.Field()  # e.g. "engenremap-shoegaze.html"
    genre = scrapy.Field()
    track_count = scrapy.Field()
    source = scrapy.Field()
    snapshot = scrapy.Field()
