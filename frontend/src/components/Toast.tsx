export default function Toast({ message }: { message: string | null }) {
  return (
    <div className={`toast${message ? ' on' : ''}`} role="status" aria-live="polite">
      {message}
    </div>
  );
}
