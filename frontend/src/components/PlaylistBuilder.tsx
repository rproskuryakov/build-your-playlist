import { useState } from 'react';

interface Track {
  title: string;
  artist: string;
}

const API_URL = import.meta.env.PUBLIC_API_URL ?? 'http://localhost:8000';

export default function PlaylistBuilder() {
  const [prompt, setPrompt] = useState('');
  const [tracks, setTracks] = useState<Track[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${API_URL}/api/playlists`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt }),
      });
      if (!res.ok) throw new Error(`Request failed: ${res.status}`);
      const data: { tracks: Track[] } = await res.json();
      setTracks(data.tracks);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unknown error');
    } finally {
      setLoading(false);
    }
  }

  return (
    <section>
      <form onSubmit={onSubmit}>
        <textarea
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder="Describe the playlist you want…"
          rows={3}
        />
        <button type="submit" disabled={loading || !prompt.trim()}>
          {loading ? 'Building…' : 'Build playlist'}
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      <ol>
        {tracks.map((t, i) => (
          <li key={i}>
            {t.artist} — {t.title}
          </li>
        ))}
      </ol>
    </section>
  );
}
