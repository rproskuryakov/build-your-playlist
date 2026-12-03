import { useEffect, useRef, useState } from 'react';
import { playlistDescription, playlistName, sleep, USE_FIXTURES } from '../lib/api';
import { createSpotifyPlaylist, LoginRequired, rememberPlaylist } from '../lib/spotify';
import type { Track } from '../lib/types';

type Service = 'spotify';
type State = { status: 'idle' | 'working' | 'done' | 'error'; url?: string; message?: string };

const LABEL: Record<Service, string> = { spotify: 'Spotify' };

interface Props {
  prompt: string;
  tracks: Track[];
  /** Create the Spotify playlist right away, used after coming back from Spotify's login. */
  autoStartSpotify?: boolean;
}

export default function SaveButtons({ prompt, tracks, autoStartSpotify }: Props) {
  const [state, setState] = useState<Record<Service, State>>({
    spotify: { status: 'idle' },
  });
  const started = useRef(false);

  const set = (s: Service, v: State) => setState((prev) => ({ ...prev, [s]: v }));

  async function save(service: Service) {
    set(service, { status: 'working' });
    const name = playlistName(prompt);
    const description = playlistDescription(prompt);
    try {
      let url: string;
      if (USE_FIXTURES) {
        await sleep(900);
        url = 'https://open.spotify.com';
      } else {
        url = await createSpotifyPlaylist(name, description, tracks);
      }
      set(service, { status: 'done', url });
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

  return (
    <div className="save">
      {(['spotify'] as Service[]).map((s) => {
        const st = state[s];
        return (
          <div key={s} className="save-item">
            {st.status === 'done' ? (
              <a className="open" href={st.url} target="_blank" rel="noopener noreferrer">
                Open in {LABEL[s]}
              </a>
            ) : (
              <button type="button" className="secondary" disabled={st.status === 'working'} onClick={() => save(s)}>
                {st.status === 'working' ? 'Creating…' : `Save to ${LABEL[s]}`}
              </button>
            )}
            {st.status === 'error' && (
              <p role="alert" className="error small">
                {st.message}
              </p>
            )}
            {st.status === 'done' && (
              <p role="status" className="saved small">
                Playlist created in {LABEL[s]}.
              </p>
            )}
          </div>
        );
      })}
    </div>
  );
}
