/**
 * Cloudflare Worker in front of the static site.
 *
 * /api/* is forwarded to the FastAPI backend (BACKEND_URL), so the browser only ever talks to
 * this domain. That keeps the Spotify login session cookie first-party. Everything else is
 * served from the static Astro build.
 */
interface Env {
  ASSETS: { fetch(request: Request): Promise<Response> };
  BACKEND_URL: string;
  /** Shared with the backend's PROXY_SECRET (`wrangler secret put PROXY_SECRET`). */
  PROXY_SECRET?: string;
  /** Per-IP burst limit on POST /api/playlists (the `ratelimits` binding in wrangler.jsonc). */
  PLAYLIST_LIMITER?: { limit(options: { key: string }): Promise<{ success: boolean }> };
}

const RATE_LIMITED = {
  detail: { message: "You're making playlists quickly. Wait a minute, then try again.", scope: 'minute' },
};

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    if (!url.pathname.startsWith('/api/')) return env.ASSETS.fetch(request);

    const ip = request.headers.get('CF-Connecting-IP') ?? 'unknown';
    if (request.method === 'POST' && url.pathname === '/api/playlists' && env.PLAYLIST_LIMITER) {
      const { success } = await env.PLAYLIST_LIMITER.limit({ key: ip });
      if (!success) return Response.json(RATE_LIMITED, { status: 429, headers: { 'Retry-After': '60' } });
    }

    const target = new URL(url.pathname + url.search, env.BACKEND_URL);
    const upstream = new Request(target, request);
    // The backend trusts X-Client-IP only alongside the secret, and refuses /api/* without it.
    upstream.headers.set('X-Client-IP', ip);
    if (env.PROXY_SECRET) upstream.headers.set('X-Proxy-Secret', env.PROXY_SECRET);
    else upstream.headers.delete('X-Proxy-Secret');
    // Let the backend see the public host, e.g. to build absolute URLs.
    upstream.headers.set('X-Forwarded-Host', url.host);
    upstream.headers.set('X-Forwarded-Proto', url.protocol.replace(':', ''));
    // Spotify redirects (login/callback) must reach the browser untouched.
    return fetch(upstream, { redirect: 'manual' });
  },
};
