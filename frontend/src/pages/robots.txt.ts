import type { APIRoute } from 'astro';

// Search and AI answer crawlers are welcome on the public page; /api/ is the backend proxy.
export const GET: APIRoute = ({ site }) => {
  const lines = ['User-agent: *', 'Allow: /', 'Disallow: /api/', ''];
  if (site) lines.push(`Sitemap: ${new URL('sitemap.xml', site)}`, '');
  return new Response(lines.join('\n'), { headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
};
