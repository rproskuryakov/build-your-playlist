import { API_URL } from './api';
import type { Track } from './types';

/** Thrown when the user has to log in to Spotify first. */
export class LoginRequired extends Error {
  constructor(public loginUrl: string) {
    super('Log in to Spotify first.');
  }
}

export async function createSpotifyPlaylist(name: string, description: string, tracks: Track[]): Promise<string> {
  const ids = tracks.map((t) => t.spotifyId).filter((id): id is string => !!id);
  if (ids.length === 0) throw new Error('These tracks have no Spotify ids, so there is nothing to add.');
  const res = await fetch(`${API_URL}/api/spotify/playlists`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, description, track_ids: ids }),
  });
  if (res.status === 401) {
    const body = await res.json().catch(() => null);
    throw new LoginRequired(`${API_URL}${body?.detail?.login_url ?? '/api/spotify/login'}`);
  }
  if (!res.ok) throw new Error('Spotify could not create the playlist. Try again.');
  return (await res.json()).url as string;
}

// The generated playlist has to survive the round trip through Spotify's login page.
const KEY = 'pending-spotify-save';

export function rememberPlaylist(prompt: string, tracks: Track[]) {
  sessionStorage.setItem(KEY, JSON.stringify({ prompt, tracks }));
}

export function takeRememberedPlaylist(): { prompt: string; tracks: Track[] } | null {
  const raw = sessionStorage.getItem(KEY);
  sessionStorage.removeItem(KEY);
  try {
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}
