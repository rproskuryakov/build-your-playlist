import { API_URL } from './api';
import type { Track } from './types';

/* eslint-disable @typescript-eslint/no-explicit-any */
const SCRIPT = 'https://js-cdn.music.apple.com/musickit/v3/musickit.js';

function loadMusicKit(): Promise<any> {
  const w = window as any;
  if (w.MusicKit) return Promise.resolve(w.MusicKit);
  return new Promise((resolve, reject) => {
    document.addEventListener('musickitloaded', () => resolve(w.MusicKit), { once: true });
    const s = document.createElement('script');
    s.src = SCRIPT;
    s.async = true;
    s.onerror = () => reject(new Error('Apple Music could not be loaded.'));
    document.head.appendChild(s);
  });
}

async function postJson(path: string, body: unknown) {
  const res = await fetch(`${API_URL}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error('Apple Music is not available right now.');
  return res.json();
}

/** Creates the playlist in the user's Apple Music library and returns a link to it. */
export async function createAppleMusicPlaylist(name: string, description: string, tracks: Track[]): Promise<string> {
  const tokenRes = await fetch(`${API_URL}/api/apple-music/token`);
  if (!tokenRes.ok) throw new Error('Apple Music is not available right now.');
  const { token } = await tokenRes.json();

  const MusicKit = await loadMusicKit();
  await MusicKit.configure({ developerToken: token, app: { name: 'Build your playlist', build: '1.0' } });
  const music = MusicKit.getInstance();
  // Must run from the click that started this function, or the browser blocks the sign-in window.
  await music.authorize();

  const { songIds, missing } = await postJson('/api/apple-music/resolve', {
    tracks: tracks.map(({ title, artist }) => ({ title, artist })),
  });
  if (songIds.length === 0) throw new Error('None of these tracks were found on Apple Music.');

  const res = await music.api.music('/v1/me/library/playlists', {}, {
    fetchOptions: {
      method: 'POST',
      body: JSON.stringify({
        attributes: { name, description },
        relationships: { tracks: { data: songIds.map((id: string) => ({ id, type: 'songs' })) } },
      }),
    },
  });
  const id = res?.data?.data?.[0]?.id;
  if (!id) throw new Error('Apple Music could not create the playlist. Try again.');
  void missing;
  return `https://music.apple.com/library/playlist/${id}`;
}
