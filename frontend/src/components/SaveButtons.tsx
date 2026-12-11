import { useEffect, useRef, useState } from 'react';
import { playlistDescription, playlistName, sleep, USE_FIXTURES } from '../lib/api';
import { createAppleMusicPlaylist } from '../lib/appleMusic';
import { csvFilename, downloadCsv, spotifyLinks } from '../lib/export';
import { createSpotifyPlaylist, LoginRequired, rememberPlaylist } from '../lib/spotify';
import type { Track } from '../lib/types';

type Service = 'spotify' | 'apple';
type State = { status: 'idle' | 'working' | 'done' | 'error'; url?: string; shared?: boolean; message?: string };

const LABEL: Record<Service, string> = { spotify: 'Spotify', apple: 'Apple Music' };

interface Props {
  prompt: string;
  tracks: Track[];
  /** Create the Spotify playlist right away, used after coming back from Spotify's login. */
  autoStartSpotify?: boolean;
  onToast?: (message: string) => void;
}

export default function SaveButtons({ prompt, tracks, autoStartSpotify, onToast }: Props) {
  const [state, setState] = useState<Record<Service, State>>({
    spotify: { status: 'idle' },
    apple: { status: 'idle' },
  });
  const [copied, setCopied] = useState<'idle' | 'done' | 'failed'>('idle');
  const started = useRef(false);

  async function copyLinks() {
    try {
      await navigator.clipboard.writeText(spotifyLinks(tracks));
      setCopied('done');
      onToast?.('Spotify links copied');
    } catch {
      setCopied('failed');
    }
  }

  const set = (s: Service, v: State) => setState((prev) => ({ ...prev, [s]: v }));

  async function save(service: Service) {
    set(service, { status: 'working' });
    const name = playlistName(prompt);
    const description = playlistDescription(prompt);
    try {
      let url: string;
      let shared = false;
      if (USE_FIXTURES) {
        await sleep(900);
        url = service === 'spotify' ? 'https://open.spotify.com' : 'https://music.apple.com';
      } else if (service === 'spotify') {
        ({ url, shared } = await createSpotifyPlaylist(name, description, tracks));
      } else {
        url = await createAppleMusicPlaylist(name, description, tracks);
      }
      set(service, { status: 'done', url, shared });
    } catch (err) {
      if (err instanceof LoginRequired) {
        rememberPlaylist(prompt, tracks);
        window.location.href = err.loginUrl;
        return;
      }
      set(service, { status: 'error', message: err instanceof Error ? err.message : 'Something went wrong. Try again.' });
    }
  }

  useEffect(() => {
    if (autoStartSpotify && !started.current) {
      started.current = true;
      save('spotify');
    }
  }, [autoStartSpotify]);

  const messages = (['spotify', 'apple'] as Service[]).map((s) => {
    const st = state[s];
    if (st.status === 'error')
      return (
        <p key={s} role="alert" className="error-msg small">
          {st.message}
        </p>
      );
    if (st.status === 'done')
      return (
        <p key={s} role="status" className="note">
          {st.shared ? 'Open it and tap + to save it to your library.' : `Playlist created in ${LABEL[s]}.`}
        </p>
      );
    return null;
  });

  return (
    <>
      <div className="actions">
        {(['spotify', 'apple'] as Service[]).map((s) => {
          const st = state[s];
          const cls = s === 'spotify' ? 'btn green' : 'btn alt';
          return st.status === 'done' ? (
            <a key={s} className={cls} href={st.url} target="_blank" rel="noopener noreferrer">
              Open in {LABEL[s]}
            </a>
          ) : (
            <button key={s} type="button" className={cls} disabled={st.status === 'working'} onClick={() => save(s)}>
              {st.status === 'working' ? 'Creating…' : s === 'spotify' ? 'Save to Spotify' : 'Apple Music'}
            </button>
          );
        })}
        <button type="button" className="btn alt" onClick={copyLinks}>
          Copy links
        </button>
        <button
          type="button"
          className="btn alt"
          onClick={() => {
            downloadCsv(csvFilename(playlistName(prompt)), tracks);
            onToast?.('CSV downloaded');
          }}
        >
          Download CSV
        </button>
      </div>
      {messages}
      {copied === 'done' && (
        <p role="status" className="note">
          Copied. Paste them into a playlist in the Spotify desktop app.
        </p>
      )}
      {copied === 'failed' && (
        <p role="alert" className="error-msg small">
          Your browser blocked copying. Use Download CSV instead.
        </p>
      )}
    </>
  );
}
