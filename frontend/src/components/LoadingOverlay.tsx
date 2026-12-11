import { useEffect, useState } from 'react';

const STATUS = ['Reading your prompt', 'Finding genres', 'Matching artists', 'Reranking tracks', 'Cutting the tape'];
const PILLS = ['Reading', 'Finding', 'Matching', 'Reranking', 'Cutting'];

/**
 * The "recording" overlay on the cassette label. The five steps advance on a timer while the
 * request is pending and wait on the last one: the overlay is removed only when data arrives.
 */
export default function LoadingOverlay() {
  const [step, setStep] = useState(0);
  const [counter, setCounter] = useState(0);

  useEffect(() => {
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const base = reduced ? 200 : 700;
    let timer: ReturnType<typeof setTimeout>;
    const next = (i: number) => {
      timer = setTimeout(() => {
        setStep(i);
        if (i < STATUS.length - 1) next(i + 1);
      }, base + Math.random() * 400);
    };
    next(1);
    const tick = setInterval(() => setCounter((n) => (n + 7) % 1000), 90);
    return () => {
      clearTimeout(timer);
      clearInterval(tick);
    };
  }, []);

  return (
    <div className="rec-overlay" role="status" aria-live="polite">
      <div className="st">{STATUS[step]}…</div>
      <div className="steps">
        {PILLS.map((p, i) => (
          <span key={p} className={i < step ? 'done' : i === step ? 'on' : ''}>
            {p}
          </span>
        ))}
      </div>
      <div className="bar">
        <i style={{ width: `${((step + 1) / STATUS.length) * 100}%` }} />
      </div>
      <div className="ctr">
        <span>Tape counter</span>
        <span className="digits">{String(counter).padStart(3, '0')}</span>
      </div>
    </div>
  );
}
