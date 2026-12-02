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
