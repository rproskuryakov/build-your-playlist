import type { APIRoute } from 'astro';
import { DESCRIPTION, FAQ, SITE_NAME } from '../data/seo';

// Plain-text summary for LLM crawlers and assistants (llms.txt convention).
export const GET: APIRoute = ({ site }) => {
  const body = [
    `# ${SITE_NAME}`,
    '',
    `> ${DESCRIPTION}`,
    '',
    ...(site ? [`- [Home](${new URL('/', site)}): the playlist builder`, ''] : []),
    '## FAQ',
    '',
    ...FAQ.flatMap(({ q, a }) => [`### ${q}`, a, '']),
  ].join('\n');
  return new Response(body, { headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
};
