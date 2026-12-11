import type { Track } from '../lib/types';
import data from './tracks.json';

// Used when PUBLIC_USE_FIXTURES=true (`npm run deploy:fixtures`), so the site works without the
// backend. Real Spotify tracks, generated from backend/app/fixtures_data.json; the ranking mirrors
// backend/app/fixtures.py.
const tracks = data as (Track & { tags: string })[];

const words = (text: string) =>
  new Set(
    (text.toLowerCase().match(/[a-z0-9']+/g) ?? []).filter((w) => w.length > 2).map((w) => w.replace(/s$/, '')),
  );

export function searchFixtures(prompt: string): Track[] {
  const wanted = words(prompt);
  return tracks
    .map((t, i) => {
      const have = words(`${t.title} ${t.artist} ${t.tags}`);
      return { t, i, score: [...wanted].filter((w) => have.has(w)).length };
    })
    .sort((a, b) => b.score - a.score || a.i - b.i)
    .map(({ t: { tags: _tags, ...track } }) => track);
}

export const examplePrompts = [
  'Late night drive through a neon city',
  'Rainy Sunday, slow acoustic mornings',
  'High energy for a 5k run',
];
