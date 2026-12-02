from itemadapter import ItemAdapter


class PostgresPipeline:
    """Placeholder: upsert genres into Postgres once the schema is defined."""

    def process_item(self, item, spider):
        return ItemAdapter(item).item
