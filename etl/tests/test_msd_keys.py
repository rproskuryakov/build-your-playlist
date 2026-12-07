from etl_msd.keys import normalize, song_key, title_key


def test_normalize_drops_accents_case_punctuation_and_leading_the():
    assert normalize("The Beatles") == "beatles"
    assert normalize("Sigur Rós") == "sigur ros"
    assert normalize("Simon & Garfunkel") == "simon and garfunkel"
    assert normalize("AC/DC") == "ac dc"


def test_title_key_drops_version_notes():
    assert title_key("Help! - Remastered 2009") == "help"
    assert title_key("Halo (Live) [Bonus Track]") == "halo"
    assert title_key("Crazy feat. Someone") == "crazy"


def test_title_key_keeps_a_title_that_is_only_a_note():
    assert title_key("(Untitled)") == "untitled"


def test_song_key_matches_spotify_and_msd_spellings():
    assert song_key("The Beatles", "Let It Be - Remastered 2009") == song_key("Beatles", "Let it be")
