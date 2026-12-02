// Production builds call the same origin: the Cloudflare Worker forwards /api/* to the backend.
// Local development talks to the backend directly, unless PUBLIC_API_URL says otherwise.
export const API_URL: string = import.meta.env.PUBLIC_API_URL ?? (import.meta.env.PROD ? '' : 'http://127.0.0.1:8000');
export const USE_FIXTURES = import.meta.env.PUBLIC_USE_FIXTURES === 'true';

export const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export function playlistName(prompt: string): string {
  const text = prompt.trim().replace(/\s+/g, ' ');
  const name = text.charAt(0).toUpperCase() + text.slice(1);
  return name.length > 60 ? `${name.slice(0, 57)}…` : name;
}

export const playlistDescription = (prompt: string) =>
  `Made with Build your playlist from: "${prompt.trim()}"`.slice(0, 300);
