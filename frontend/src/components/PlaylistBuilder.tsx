import { useEffect, useState } from 'react';
import { examplePrompts, searchFixtures } from '../fixtures/playlist';
import { API_URL, USE_FIXTURES } from '../lib/api';
import { SPOTIFY_NOT_ALLOWED, takeRememberedPlaylist } from '../lib/spotify';
import type { Track } from '../lib/types';
import SaveButtons from './SaveButtons';

const searchTerm = (t: Track) => encodeURIComponent(`${t.artist} ${t.title}`);
const spotifyHref = (t: Track) => t.spotifyUrl ?? `https://open.spotify.com/search/${searchTerm(t)}`;
const appleMusicHref = (t: Track) => t.appleMusicUrl ?? `https://music.apple.com/search?term=${searchTerm(t)}`;


async function fetchPlaylist(prompt: string): Promise<Track[]> {
  if (USE_FIXTURES) {
    await new Promise((r) => setTimeout(r, 700));
    return searchFixtures(prompt);
  }
  const res = await fetch(`${API_URL}/api/playlists`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ prompt }),
  });
  if (res.status === 429) {
    // The Worker (per minute) and the backend (per day) both answer with a message to show.
    const body = await res.json().catch(() => null);
    throw new Error(body?.detail?.message ?? "You've reached the demo's limit. Try again later.");
  }
  if (!res.ok) throw new Error(`The server answered with ${res.status}. Try again in a moment.`);
  const data: { tracks: Track[] } = await res.json();
  return data.tracks;
}

export default function PlaylistBuilder() {
  const [prompt, setPrompt] = useState('');
  const [tracks, setTracks] = useState<Track[] | null>(null);
  const [builtFrom, setBuiltFrom] = useState('');
  const [round, setRound] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [resumeSpotify, setResumeSpotify] = useState(false);

  // Back from Spotify's login: restore the playlist and finish saving it.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const result = params.get('spotify');
    if (!result) return;
    window.history.replaceState({}, '', window.location.pathname);
    const saved = takeRememberedPlaylist();
    if (saved) {
      setPrompt(saved.prompt);
      setTracks(saved.tracks);
      setBuiltFrom(saved.prompt);
      setRound((r) => r + 1);
    }
    if (result === 'connected' && saved) setResumeSpotify(true);
    else if (result === 'not_allowed') setError(SPOTIFY_NOT_ALLOWED);
    else if (result !== 'connected') setError('Spotify login did not finish. Try saving again.');
  }, []);

  async function build(text: string) {
    setLoading(true);
    setError(null);
    try {
      setTracks(await fetchPlaylist(text));
      setBuiltFrom(text);
      setRound((r) => r + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong. Try again.');
    } finally {
      setLoading(false);
    }
  }

  function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (prompt.trim()) build(prompt.trim());
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      if (prompt.trim() && !loading) build(prompt.trim());
    }
  }

  return (
    <div className="builder">
      <form onSubmit={onSubmit}>
        <label className="sr-only" htmlFor="prompt">
          Describe the playlist you want
        </label>
        <textarea
          id="prompt"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder="Describe the playlist you want"
          rows={2}
        />
        <div className="actions">
          <button type="submit" disabled={loading || !prompt.trim()}>
            {loading ? 'Building…' : 'Build playlist'}
          </button>
          {!tracks && (
            <ul className="examples">
              {examplePrompts.map((p) => (
                <li key={p}>
                  <button type="button" className="link" onClick={() => setPrompt(p)}>
                    {p}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </form>

      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}

      <div aria-live="polite" aria-busy={loading}>
        {tracks && tracks.length === 0 && (
          <p className="empty">No tracks matched that description. Try naming a genre or a mood.</p>
        )}
        {tracks && tracks.length > 0 && (
          <SaveButtons key={`save-${round}`} prompt={builtFrom} tracks={tracks} autoStartSpotify={resumeSpotify} />
        )}
        {tracks && tracks.length > 0 && (
          <ol className="tracks" key={round}>
            {tracks.map((t, i) => (
              <li key={`${t.artist}-${t.title}`} style={{ ['--i' as string]: i }}>
                <span className="n">{String(i + 1).padStart(2, '0')}</span>
                <span className="title">{t.title}</span>
                <span className="artist">{t.artist}</span>
                <span className="genre">{t.genre}</span>
                <span className="listen">
                  <a href={spotifyHref(t)} target="_blank" rel="noopener noreferrer" aria-label={`Listen to ${t.title} on Spotify`}>
                    Spotify
                  </a>
                  <a href={appleMusicHref(t)} target="_blank" rel="noopener noreferrer" aria-label={`Listen to ${t.title} on Apple Music`}>
                    Apple Music
                  </a>
                </span>
              </li>
            ))}
          </ol>
        )}
      </div>
    </div>
  );
}
