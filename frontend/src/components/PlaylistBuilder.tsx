import { useEffect, useRef, useState, type ReactNode } from 'react';
import { examplePrompts, searchFixtures } from '../fixtures/playlist';
import { API_URL, USE_FIXTURES } from '../lib/api';
import { currentSkin, type Skin } from '../lib/skin';
import { SPOTIFY_NOT_ALLOWED, takeRememberedPlaylist } from '../lib/spotify';
import type { Track } from '../lib/types';
import LoadingOverlay from './LoadingOverlay';
import SaveButtons from './SaveButtons';
import Toast from './Toast';

const MAX = 160;
const MIN_RECORD_MS = 3200;
const PLACEHOLDER: Record<Skin, string> = {
  tape: 'rainy-day jazz for coding…',
  neon: '3am drive through a neon city…',
};

const searchTerm = (t: Track) => encodeURIComponent(`${t.artist} ${t.title}`);
const spotifyHref = (t: Track) => t.spotifyUrl ?? `https://open.spotify.com/search/${searchTerm(t)}`;
const appleMusicHref = (t: Track) => t.appleMusicUrl ?? `https://music.apple.com/search?term=${searchTerm(t)}`;

async function fetchPlaylist(prompt: string): Promise<Track[]> {
  if (USE_FIXTURES) {
    await new Promise((r) => setTimeout(r, 700));
    return searchFixtures(prompt);
  }
  const res = await fetch(`${API_URL}/api/playlists`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ prompt }),
  });
  if (res.status === 429) {
    // The Worker (per minute) and the backend (per day) both answer with a message to show.
    const body = await res.json().catch(() => null);
    throw new Error(body?.detail?.message ?? "You've reached the demo's limit. Try again later.");
  }
  if (!res.ok) throw new Error(`The server answered with ${res.status}. Try again in a moment.`);
  const data: { tracks: Track[] } = await res.json();
  return data.tracks;
}

function TrackRows({ tracks, offset }: { tracks: Track[]; offset: number }) {
  return (
    <ol>
      {tracks.map((t, i) => (
        <li key={`${t.artist}-${t.title}`}>
          <span className="n">{String(i + offset).padStart(2, '0')}</span>
          <span>
            <span className="tt">{t.title}</span>
            <span className="ar">
              {t.artist}
              {t.genre ? ` · ${t.genre}` : ''}
            </span>
          </span>
          <span className="row-links">
            <a href={spotifyHref(t)} target="_blank" rel="noopener noreferrer" aria-label={`Listen to ${t.title} on Spotify`}>
              Spotify
            </a>
            <a href={appleMusicHref(t)} target="_blank" rel="noopener noreferrer" aria-label={`Listen to ${t.title} on Apple Music`}>
              Apple Music
            </a>
          </span>
        </li>
      ))}
    </ol>
  );
}

export default function PlaylistBuilder({ children }: { children?: ReactNode }) {
  const [prompt, setPrompt] = useState('');
  const [tracks, setTracks] = useState<Track[] | null>(null);
  const [builtFrom, setBuiltFrom] = useState('');
  const [round, setRound] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [resumeSpotify, setResumeSpotify] = useState(false);
  const [skin, setSkin] = useState<Skin>('tape');
  const [toast, setToast] = useState<string | null>(null);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const result = useRef<HTMLElement>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout>>(undefined);

  function showToast(message: string) {
    setToast(message);
    clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 1800);
  }

  useEffect(() => {
    setSkin(currentSkin());
    const onSkin = () => setSkin(currentSkin());
    window.addEventListener('skinchange', onSkin);
    return () => window.removeEventListener('skinchange', onSkin);
  }, []);

  // Back from Spotify's login: restore the playlist and finish saving it.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const outcome = params.get('spotify');
    if (!outcome) return;
    params.delete('spotify');
    const rest = params.toString();
    window.history.replaceState({}, '', window.location.pathname + (rest ? `?${rest}` : ''));
    const saved = takeRememberedPlaylist();
    if (saved) {
      setPrompt(saved.prompt);
      setTracks(saved.tracks);
      setBuiltFrom(saved.prompt);
      setRound((r) => r + 1);
    }
    if (outcome === 'connected' && saved) setResumeSpotify(true);
    else if (outcome === 'not_allowed') setError(SPOTIFY_NOT_ALLOWED);
    else if (outcome !== 'connected') setError('Spotify login did not finish. Try saving again.');
  }, []);

  // Bring a new result into view.
  useEffect(() => {
    if (round > 0) result.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, [round]);

  async function build(raw: string) {
    const text = raw.trim();
    if (loading) return;
    if (!text) {
      showToast('Write something on the label first');
      textarea.current?.focus();
      return;
    }
    setLoading(true);
    setError(null);
    try {
      // Keep the tape rolling for a moment even when the answer is instant, so the recording shows.
      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      const [found] = await Promise.all([fetchPlaylist(text), new Promise((r) => setTimeout(r, reduced ? 300 : MIN_RECORD_MS))]);
      setTracks(found);
      setBuiltFrom(text);
      setRound((r) => r + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong. Try again.');
    } finally {
      setLoading(false);
    }
  }

  function surprise() {
    const pick = examplePrompts[Math.floor(Math.random() * examplePrompts.length)];
    setPrompt(pick);
    build(pick);
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      build(prompt);
    }
  }

  const sideA = tracks ? tracks.slice(0, Math.ceil(tracks.length / 2)) : [];
  const sideB = tracks ? tracks.slice(sideA.length) : [];

  return (
    <>
      <section className="deck" aria-label="Prompt">
        <form
          className={`cassette${loading ? ' loading spin' : ''}`}
          onSubmit={(e) => {
            e.preventDefault();
            build(prompt);
          }}
        >
          <i className="screw s1" />
          <i className="screw s2" />
          <i className="screw s3" />
          <i className="screw s4" />
          <div className="label">
            <div className="top">
              <b>Side A</b>
              <span>C-60 · Type II</span>
            </div>
            {loading && <LoadingOverlay />}
            <div className="rules">
              <label className="sr-only" htmlFor="prompt">
                Describe your playlist
              </label>
              <textarea
                id="prompt"
                ref={textarea}
                value={prompt}
                maxLength={MAX}
                readOnly={loading}
                onChange={(e) => setPrompt(e.target.value)}
                onKeyDown={onKeyDown}
                placeholder={PLACEHOLDER[skin]}
                aria-describedby="count"
              />
            </div>
            <div className="bot">
              <span id="count">
                {prompt.length} / {MAX}
              </span>
              <span>Write it like a mixtape label</span>
            </div>
            <div className="stripe" />
          </div>
          <div className="mech">
            <div className="trap">
              <span className="win" />
              <div className="reel" />
              <div className="tape" />
              <div className="reel" />
              <span className="base" />
              <span className="hole l" />
              <span className="hole r" />
            </div>
          </div>
        </form>
        <div className="controls">
          <button type="button" className={`btn rec${loading ? ' busy' : ''}`} disabled={loading} onClick={() => build(prompt)}>
            <i />
            {loading ? 'Recording…' : 'Record playlist'}
          </button>
          <button type="button" className="btn alt" disabled={loading} onClick={surprise}>
            Surprise me
          </button>
        </div>
        <div className="chips">
          <small>Try:</small>
          {examplePrompts.map((p) => (
            <button
              key={p}
              type="button"
              className="chip"
              onClick={() => {
                setPrompt(p);
                textarea.current?.focus();
              }}
            >
              {p}
            </button>
          ))}
        </div>
        {error && (
          <p role="alert" className="error-msg">
            {error}
          </p>
        )}
      </section>

      {children}

      {tracks && (
        <section id="result" ref={result} key={round} aria-live="polite">
          <div className="insert-head">
            <h2>Tracklist insert</h2>
            <span>Cut &amp; fold along the dashes</span>
          </div>
          {tracks.length === 0 ? (
            <p className="empty-card">No tracks matched that description. Try naming a genre or a mood.</p>
          ) : (
            <article className="jcard">
              <span className="fold" />
              <div className="spine">
                <div className="a">
                  A<br />B
                </div>
                <div className="sticker">Fresh cut</div>
                <div className="t">{builtFrom}</div>
                <div className="d">{tracks.length} tracks</div>
              </div>
              <div className="tracks">
                <div className="side">Side A</div>
                <TrackRows tracks={sideA} offset={1} />
                {sideB.length > 0 && (
                  <>
                    <div className="side">Side B</div>
                    <TrackRows tracks={sideB} offset={sideA.length + 1} />
                  </>
                )}
                <SaveButtons prompt={builtFrom} tracks={tracks} autoStartSpotify={resumeSpotify} onToast={showToast} />
              </div>
            </article>
          )}
        </section>
      )}
      <Toast message={toast} />
    </>
  );
}
