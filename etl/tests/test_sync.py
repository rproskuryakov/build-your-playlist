import mongomock

from etl_genres.sync import COLUMNS, UPSERT_SQL, read_rows, to_row


def test_to_row_fills_missing_fields_with_none_and_drops_extras():
    row = to_row({"_id": 1, "name": "pop", "x": 5, "other": "ignored"})
    assert set(row) == set(COLUMNS)
    assert row["name"] == "pop" and row["x"] == 5 and row["color"] is None


def test_read_rows_skips_docs_without_a_name():
    col = mongomock.MongoClient()["t"]["genres"]
    col.insert_many([{"name": "pop"}, {"x": 1}])
    assert [r["name"] for r in read_rows(col)] == ["pop"]


def test_upsert_sql_targets_every_column():
    assert "ON CONFLICT (name)" in UPSERT_SQL
    assert all(f"%({c})s" in UPSERT_SQL for c in COLUMNS)
