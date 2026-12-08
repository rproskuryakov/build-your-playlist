import { API_URL } from './api';
import type { Track } from './types';

/** Thrown when the user has to log in to Spotify first. */
export class LoginRequired extends Error {
  constructor(public loginUrl: string) {
    super('Log in to Spotify first.');
  }
}

/** Shown when Spotify refuses an account that is not on the app's Development Mode allowlist. */
export const SPOTIFY_NOT_ALLOWED =
  'Saving to Spotify is open to invited accounts while this demo is in testing. Use the Spotify links on each track instead.';

export interface SavedPlaylist {
  url: string;
  /** In the demo's shared Spotify account: the visitor saves it to their library with "+". */
  shared: boolean;
}

export async function createSpotifyPlaylist(name: string, description: string, tracks: Track[]): Promise<SavedPlaylist> {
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
  if (res.status === 429 || res.status === 503) {
    const body = await res.json().catch(() => null);
    const message = typeof body?.detail === 'string' ? body.detail : body?.detail?.message;
    throw new Error(message ?? 'Saving to Spotify is unavailable right now. Use Export instead.');
  }
  if (res.status === 403) {
    const body = await res.json().catch(() => null);
    if (body?.detail?.reason === 'not_allowed') throw new Error(SPOTIFY_NOT_ALLOWED);
  }
  if (!res.ok) throw new Error('Spotify could not create the playlist. Try again.');
  const body = await res.json();
  return { url: body.url, shared: !!body.shared };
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
