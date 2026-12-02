from datetime import UTC, datetime

from pymongo import MongoClient


class FailedPageStore:
    """Pages that errored, kept in MongoDB so a later run can retry them."""

    def __init__(self, collection):
        self.col = collection
        self.col.create_index("url", unique=True)

    @classmethod
    def from_settings(cls, settings):
        client = MongoClient(settings.get("MONGO_URI"))
        return cls(client[settings.get("MONGO_DB")]["failed_pages"])

    def record(self, url: str, error: str, status: int | None = None) -> None:
        self.col.update_one(
            {"url": url},
            {
                "$set": {"error": error, "status": status, "last_failed_at": datetime.now(UTC)},
                "$inc": {"attempts": 1},
                "$setOnInsert": {"first_failed_at": datetime.now(UTC)},
            },
            upsert=True,
        )

    def resolve(self, url: str) -> None:
        self.col.delete_one({"url": url})

    def pending(self, max_attempts: int = 5) -> list[str]:
        cur = self.col.find({"attempts": {"$lt": max_attempts}}, {"url": 1}).sort("last_failed_at", 1)
        return [d["url"] for d in cur]
