export interface Track {
  title: string;
  artist: string;
  genre?: string;
  spotifyId?: string;
  // Direct links, when known; otherwise the per-track buttons fall back to a search.
  spotifyUrl?: string;
  appleMusicUrl?: string;
}
