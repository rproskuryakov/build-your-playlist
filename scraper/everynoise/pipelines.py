from datetime import UTC, datetime

from itemadapter import ItemAdapter
from pymongo import MongoClient


class MongoPipeline:
    """Upserts every scraped item into MongoDB, keyed by genre name."""

    collection = "genres"

    def __init__(self, uri: str, db: str):
        self.uri, self.db_name = uri, db

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler.settings.get("MONGO_URI"), crawler.settings.get("MONGO_DB"))

    def open_spider(self, spider):
        self.client = MongoClient(self.uri)
        self.col = self.client[self.db_name][self.collection]
        self.col.create_index("name", unique=True)

    def close_spider(self, spider):
        self.client.close()

    def process_item(self, item, spider):
        doc = ItemAdapter(item).asdict()
        self.col.update_one(
            {"name": doc["name"]},
            {"$set": {**doc, "scraped_at": datetime.now(UTC)}},
            upsert=True,
        )
        return item
