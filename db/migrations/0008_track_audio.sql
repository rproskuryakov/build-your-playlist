-- What Essentia's audio models hear in a track's 30-second Deezer preview (etl/etl_essentia).
-- Only a few tracks per artist are analyzed, and the views below average them per artist:
-- search ranks artists, so that is where the tags are used. The MTG models are licensed
-- CC BY-NC-SA 4.0, for non-commercial use only.

-- One row per track the loader has tried, so a rerun skips it. Only rows with status 'ok'
-- carry scores; the others record why there was nothing to analyze.
CREATE TABLE track_audio (
    spotify_id        text PRIMARY KEY REFERENCES tracks (spotify_id) ON DELETE CASCADE,
    artist_spotify_id text NOT NULL,
    status            text NOT NULL,  -- ok, no_match (not found on Deezer), no_preview, error
    deezer_id         bigint,
    model_version     text,           -- which models scored it (etl_essentia.models.MODEL_VERSION)
    -- Classifier probabilities, 0 to 1, from Discogs-EffNet embeddings.
    danceable         real,
    aggressive        real,
    happy             real,
    party             real,
    relaxed           real,
    sad               real,
    acoustic          real,
    electronic        real,
    voice             real,           -- 1 - instrumental
    female            real,           -- of the voice; meaningless when voice is low
    bright            real,           -- timbre: bright rather than dark
    reverb            real,           -- wet rather than dry
    -- Regressions, roughly 0 to 1: how mainstream (approachability) and how demanding of
    -- the listener's attention (engagement) the music is.
    approachability   real,
    engagement        real,
    -- DEAM regression on MusiCNN embeddings, 1 (low) to 9 (high).
    valence           real,
    arousal           real,
    -- Mean Discogs-EffNet embedding over the preview: audio similarity between tracks, and
    -- new classifiers later without downloading the audio again.
    embedding         vector(1280),
    analyzed_at       timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX track_audio_artist_idx ON track_audio (artist_spotify_id);

-- Labels from the multi-class models: the 400 Discogs styles ('discogs'), and the
-- MTG-Jamendo moods and themes ('mood') and instruments ('instrument'). Only each
-- track's top labels above a floor are kept (etl_essentia.models).
CREATE TABLE track_audio_labels (
    spotify_id text NOT NULL REFERENCES track_audio (spotify_id) ON DELETE CASCADE,
    source     text NOT NULL,
    label      text NOT NULL,
    score      real NOT NULL,
    PRIMARY KEY (spotify_id, source, label)
);

-- Per-artist means over the artist's analyzed tracks. Refreshed by etl/etl_essentia.
CREATE MATERIALIZED VIEW artist_audio AS
SELECT artist_spotify_id AS spotify_id,
       count(*)::integer AS track_count,
       avg(danceable)::real AS danceable, avg(aggressive)::real AS aggressive,
       avg(happy)::real AS happy, avg(party)::real AS party, avg(relaxed)::real AS relaxed,
       avg(sad)::real AS sad, avg(acoustic)::real AS acoustic, avg(electronic)::real AS electronic,
       avg(voice)::real AS voice, avg(female)::real AS female, avg(bright)::real AS bright,
       avg(reverb)::real AS reverb, avg(approachability)::real AS approachability,
       avg(engagement)::real AS engagement, avg(valence)::real AS valence, avg(arousal)::real AS arousal,
       avg(embedding) AS embedding
FROM track_audio
WHERE status = 'ok'
GROUP BY artist_spotify_id;

CREATE UNIQUE INDEX artist_audio_pk ON artist_audio (spotify_id);

-- A label's score per artist is its mean over all the artist's analyzed tracks, with 0
-- for tracks where it was not kept, so one track cannot carry a label for the artist.
CREATE MATERIALIZED VIEW artist_audio_labels AS
SELECT t.artist_spotify_id AS spotify_id, l.source, l.label,
       (sum(l.score) / a.track_count)::real AS score,
       count(*)::integer AS track_count
FROM track_audio_labels l
JOIN track_audio t USING (spotify_id)
JOIN artist_audio a ON a.spotify_id = t.artist_spotify_id
GROUP BY t.artist_spotify_id, l.source, l.label, a.track_count;

CREATE UNIQUE INDEX artist_audio_labels_pk ON artist_audio_labels (spotify_id, source, label);
CREATE INDEX artist_audio_labels_label_idx ON artist_audio_labels (source, label);
