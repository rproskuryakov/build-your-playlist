# Audio features: what is available

Checked on 2026-12-07.

## Spotify Web API

With this app's client credentials:

| Endpoint | Result |
|---|---|
| `GET /v1/audio-features/{id}` | 403 |
| `GET /v1/audio-analysis/{id}` | 403 |
| `GET /v1/tracks/{id}` | 200, but `popularity` and `preview_url` are empty |

Spotify restricted the audio endpoints for apps without extended access in late 2024.
Danceability, energy, valence, tempo and the rest are not available to us from Spotify,
and neither is track popularity.

## Stored preview URLs

`tracks.preview_url` holds 30-second MP3 previews from the everynoise captures:

- 1,032,751 of 1,169,096 tracks (88.3%) have one.
- 8,291 of 8,378 artists (99%) have at least one track with a preview.
- 200 of 200 randomly sampled URLs still served audio.
- About 360 KB per clip, so about 370 GB to stream all of them. Only computed features
  would need to be kept.

These URLs cannot be refreshed: the API no longer returns previews to this app, so new
tracks get none, and Spotify could switch the old URLs off at any time.

Computing features from them (for example Essentia's tempo, key, danceability and mood
models, or VGGish embeddings for track similarity) would cover almost the whole catalog.
**Open risk:** Spotify's Developer Terms restrict analysing Spotify content and using it
for machine learning. Not decided yet.

## Million Song Dataset

`etl/etl_msd` (migration 0009) loads tempo, key, mode, loudness, time signature and year,
plus Last.fm tags, for catalog tracks that match MSD by artist and title:

- 131,059 of 1,169,096 tracks (11.2%) match; MSD stops in 2011. 130,702 of them have a tempo.
- 101,851 tracks have Last.fm tags, which roll up to 2,683 of 8,378 artists (`artist_tags`).
- 99,418 similar-artist links (Last.fm) between 2,562 artists.
- Non-commercial use only (Last.fm tags are CC BY-NC-SA).

Last.fm tags could be spread from matched artists to the rest (through genres, "fans also
like" and the artist description embeddings), but tempo, key and loudness cannot be
predicted without audio.

## Other datasets considered

- **AudioSet**: CC BY 4.0, but its clips are YouTube segments with no artist or title, so
  they cannot be joined to the catalog. Its VGGish model is the useful part.
- **FMA** and **MTG-Jamendo**: Creative Commons music by independent artists, with little
  overlap with the catalog. MTG-Jamendo's mood/theme labels (non-commercial) are what
  Essentia's mood models are trained on.
