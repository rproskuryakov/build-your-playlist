// @ts-check
import { defineConfig } from 'astro/config';
import react from '@astrojs/react';

// https://astro.build/config
// Public origin of the deployed site (e.g. https://playlist.example.com). Needed for canonical,
// Open Graph URLs, the sitemap and robots.txt; those are left out when it is unset.
export default defineConfig({
  site: process.env.PUBLIC_SITE_URL || undefined,
  integrations: [react()],
});
