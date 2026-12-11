import { useEffect, useState } from 'react';
import { applySkin, currentSkin, type Skin } from '../lib/skin';

const SKINS: { id: Skin; label: string }[] = [
  { id: 'tape', label: 'Cream tape' },
  { id: 'neon', label: 'Night drive' },
];

export default function SkinSwitcher() {
  const [skin, setSkin] = useState<Skin>('tape');
  useEffect(() => setSkin(currentSkin()), []);
  return (
    <div className="skins" role="group" aria-label="Skin">
      {SKINS.map((s) => (
        <button
          key={s.id}
          type="button"
          aria-pressed={skin === s.id}
          onClick={() => {
            applySkin(s.id, true);
            setSkin(s.id);
          }}
        >
          {s.label}
        </button>
      ))}
    </div>
  );
}
