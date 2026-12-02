import type { Track } from '../components/PlaylistBuilder';

// Used when PUBLIC_USE_FIXTURES=true, so the UI can be developed without the backend.
export const fixtureTracks: Track[] = [
  { title: 'Night Drive', artist: 'Kavinsky', genre: 'synthwave' },
  { title: 'A Real Hero', artist: 'College', genre: 'synthwave' },
  { title: 'Resonance', artist: 'HOME', genre: 'chillwave' },
  { title: 'Sunset', artist: 'The Midnight', genre: 'synthwave' },
  { title: 'Tech Noir', artist: 'Gunship', genre: 'dark synthwave' },
  { title: 'Nightcall', artist: 'Kavinsky', genre: 'electro house' },
  { title: 'Miami Disco', artist: 'Perturbator', genre: 'dark synthwave' },
  { title: 'Lost in Translation', artist: 'Timecop1983', genre: 'retrowave' },
];

export const examplePrompts = [
  'Late night drive through a neon city',
  'Rainy Sunday, slow acoustic mornings',
  'High energy for a 5k run',
];
