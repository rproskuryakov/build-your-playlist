export type Skin = 'tape' | 'neon';

export const currentSkin = (): Skin => (document.documentElement.dataset.skin === 'neon' ? 'neon' : 'tape');

/** Set the skin on <html>; the builder listens for `skinchange` to swap its placeholder. */
export function applySkin(skin: Skin, save = false) {
  document.documentElement.dataset.skin = skin;
  try {
    if (save) localStorage.setItem('skin', skin);
  } catch {
    /* storage can be blocked */
  }
  window.dispatchEvent(new CustomEvent('skinchange', { detail: skin }));
}
