import type { Track } from './types';

const trackUrl = (t: Track) => t.spotifyUrl ?? (t.spotifyId ? `https://open.spotify.com/track/${t.spotifyId}` : null);

/**
 * One Spotify link per line. Pasted into a playlist in Spotify's desktop app, they add
 * the tracks. This needs no Spotify login or API, so it works for everyone.
 */
export function spotifyLinks(tracks: Track[]): string {
  return tracks.map(trackUrl).filter(Boolean).join('\n');
}

const cell = (v: string) => (/[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v);

/** Title, artist and Spotify link per row: the columns playlist import tools look for. */
export function playlistCsv(tracks: Track[]): string {
  const rows = tracks.map((t) => [t.title, t.artist, trackUrl(t) ?? ''].map(cell).join(','));
  return ['Title,Artist,Spotify URL', ...rows].join('\n') + '\n';
}

export function downloadCsv(filename: string, tracks: Track[]) {
  const url = URL.createObjectURL(new Blob([playlistCsv(tracks)], { type: 'text/csv;charset=utf-8' }));
  const a = Object.assign(document.createElement('a'), { href: url, download: filename });
  a.click();
  URL.revokeObjectURL(url);
}

export function csvFilename(name: string): string {
  const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 50);
  return `${slug || 'playlist'}.csv`;
}
