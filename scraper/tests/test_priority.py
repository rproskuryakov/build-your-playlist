from everynoise.priority import rank


def test_rank_puts_artists_on_most_genre_pages_first_then_best_rank():
    pages = [{"a": 5, "b": 1}, {"a": 2, "c": 1}, {"b": 3, "d": 9}]
    assert [(r["name"], r["genre_pages"], r["best_rank"]) for r in rank(pages)] == [
        ("b", 2, 1),
        ("a", 2, 2),
        ("c", 1, 1),
        ("d", 1, 9),
    ]
