from datetime import UTC, datetime

from itemadapter import ItemAdapter
from pymongo import MongoClient

from everynoise.items import GenrePageItem, GenreTrackItem

# Item class -> (collection, fields that identify a document). Anything else is a genre.
ROUTES = {
    GenreTrackItem: ("genre_tracks", ("genre", "spotify_id")),
    GenrePageItem: ("genre_pages", ("page",)),
}
DEFAULT_ROUTE = ("genres", ("name",))


class MongoPipeline:
    """Upserts every scraped item into MongoDB, in the collection for its type."""

    def __init__(self, uri: str, db: str):
        self.uri, self.db_name = uri, db
        self.db = None

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler.settings.get("MONGO_URI"), crawler.settings.get("MONGO_DB"))

    def open_spider(self, spider):
        self.client = MongoClient(self.uri)
        self.db = self.client[self.db_name]
        for name, keys in [*ROUTES.values(), DEFAULT_ROUTE]:
            self.db[name].create_index([(k, 1) for k in keys], unique=True)

    def close_spider(self, spider):
        self.client.close()

    def process_item(self, item, spider):
        name, keys = ROUTES.get(type(item), DEFAULT_ROUTE)
        doc = ItemAdapter(item).asdict()
        self.db[name].update_one(
            {k: doc[k] for k in keys},
            {"$set": {**doc, "scraped_at": datetime.now(UTC)}},
            upsert=True,
        )
        return item
