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
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    if (!url.pathname.startsWith('/api/')) return env.ASSETS.fetch(request);

    const target = new URL(url.pathname + url.search, env.BACKEND_URL);
    const upstream = new Request(target, request);
    // Let the backend see the public host, e.g. to build absolute URLs.
    upstream.headers.set('X-Forwarded-Host', url.host);
    upstream.headers.set('X-Forwarded-Proto', url.protocol.replace(':', ''));
    // Spotify redirects (login/callback) must reach the browser untouched.
    return fetch(upstream, { redirect: 'manual' });
  },
};
