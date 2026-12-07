-- Facts from the Million Song Dataset (MSD) and its Last.fm companion, for the catalog
-- tracks that match an MSD track by artist and title (etl/etl_msd). MSD stops in 2011,
-- so only part of the catalog is covered. The data is licensed for non-commercial use.

-- Echo Nest audio analysis of the matched MSD track.
CREATE TABLE track_features (
    spotify_id      text PRIMARY KEY REFERENCES tracks (spotify_id) ON DELETE CASCADE,
    msd_track_id    text NOT NULL,
    tempo           real,      -- beats per minute
    key             smallint,  -- pitch class: 0 = C, 1 = C#, ..., 11 = B
    key_confidence  real,      -- 0 to 1
    mode            smallint,  -- 1 = major, 0 = minor
    mode_confidence real,
    loudness        real,      -- dB, mostly between -60 and 0
    time_signature  smallint,  -- beats per bar
    duration        real,      -- seconds
    year            smallint   -- of release, when MSD knows it
);

CREATE INDEX track_features_tempo_idx ON track_features (tempo);

-- Last.fm tags of the matched MSD track: genres, moods ("chill", "sad"), settings
-- ("driving"), eras. Weight is Last.fm's relative tag count, 100 for the track's top tag.
CREATE TABLE track_tags (
    spotify_id text NOT NULL REFERENCES tracks (spotify_id) ON DELETE CASCADE,
    tag        text NOT NULL,  -- lowercase, trimmed
    weight     smallint NOT NULL,
    PRIMARY KEY (spotify_id, tag)
);

-- Tags per artist, from all of the artist's matched tracks: the criteria search scores
-- artists, and an artist's tags then reach its tracks MSD does not know.
-- weight is the tag's mean weight over the artist's tagged tracks (0 to 100).
-- Refreshed by etl/etl_msd after each load.
CREATE MATERIALIZED VIEW artist_tags AS
WITH tagged AS (
    SELECT t.artist_spotify_id, count(DISTINCT tt.spotify_id) AS tracks
    FROM track_tags tt JOIN tracks t USING (spotify_id)
    WHERE t.artist_spotify_id IS NOT NULL
    GROUP BY t.artist_spotify_id
)
SELECT t.artist_spotify_id AS spotify_id, tt.tag,
       (sum(tt.weight)::real / tagged.tracks) AS weight,
       count(*)::integer AS track_count
FROM track_tags tt
JOIN tracks t USING (spotify_id)
JOIN tagged USING (artist_spotify_id)
GROUP BY t.artist_spotify_id, tt.tag, tagged.tracks;

CREATE UNIQUE INDEX artist_tags_pk ON artist_tags (spotify_id, tag);
CREATE INDEX artist_tags_tag_idx ON artist_tags (tag);

-- The tag vocabulary, with how many tracks carry each tag: what moods from a parsed
-- prompt are matched against, like track_genres for genres.
CREATE MATERIALIZED VIEW tag_names AS
SELECT tag AS name, count(*)::integer AS track_count
FROM track_tags
GROUP BY tag;

CREATE UNIQUE INDEX tag_names_name_idx ON tag_names (name);
CREATE INDEX tag_names_name_trgm_idx ON tag_names USING gist (name gist_trgm_ops);

-- Artists linked by similarity, beside everynoise's "fans also like" (artists.similar_artists).
-- source 'lastfm': Last.fm similar tracks rolled up to their artists; weight is the
-- summed similarity. source 'echonest': MSD's similar artists; weight is 1.
CREATE TABLE artist_links (
    spotify_id         text NOT NULL,  -- artists.spotify_id
    similar_spotify_id text NOT NULL,
    source             text NOT NULL,
    weight             real NOT NULL,
    PRIMARY KEY (spotify_id, similar_spotify_id, source)
);
