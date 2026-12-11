export const SITE_NAME = 'Build your playlist';
export const TITLE = 'Build your playlist: AI playlist maker for any mood, activity or vibe';
export const DESCRIPTION =
  'Describe a mood, an activity or a vibe in your own words and get a tracklist from about 18,000 artists and 2 million tracks. Save it to Spotify or Apple Music, copy the links or download a CSV.';

// Visible on the page and repeated as FAQPage JSON-LD, so answer engines quote the same text users read.
export const FAQ = [
  {
    q: 'What is Build your playlist?',
    a: 'Build your playlist is a website that turns a short description, such as "rainy-day jazz" or "90s workout", into a playlist. You write what you want to hear and it returns a tracklist.',
  },
  {
    q: 'How does the AI playlist generator work?',
    a: 'An AI model reads your description and works out the genres, artists and moods it implies. Those are matched against a catalog of about 18,000 artists and 2 million tracks built from everynoise.com genre data. Artists whose sound fits the description are ranked first, and the best tracks of each are picked.',
  },
  {
    q: 'Can I save the playlist to Spotify or Apple Music?',
    a: 'Yes. Save it to Spotify, save it to your Apple Music library, copy the Spotify links, or download the tracklist as a CSV file.',
  },
  {
    q: 'What can I type as a prompt?',
    a: 'Anything that describes music: a mood ("cozy december"), an activity ("90s workout"), a place or time ("3am neon drive"), a genre mix ("hardcore but melodic") or artists you like.',
  },
];

export function webApplicationJsonLd(url?: string, image?: string) {
  return {
    '@type': 'WebApplication',
    ...(url && { '@id': `${url}#app`, url }),
    name: SITE_NAME,
    description: DESCRIPTION,
    applicationCategory: 'MultimediaApplication',
    operatingSystem: 'Any (web browser)',
    inLanguage: 'en',
    browserRequirements: 'Requires JavaScript',
    ...(image && { image }),
    featureList: [
      'Generate a playlist from a natural-language description',
      'Save to Spotify or Apple Music',
      'Copy Spotify links or download a CSV',
    ],
  };
}

export function faqJsonLd() {
  return {
    '@type': 'FAQPage',
    mainEntity: FAQ.map(({ q, a }) => ({
      '@type': 'Question',
      name: q,
      acceptedAnswer: { '@type': 'Answer', text: a },
    })),
  };
}
