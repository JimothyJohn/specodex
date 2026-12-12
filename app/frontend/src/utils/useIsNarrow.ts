import { useEffect, useState } from 'react';

/** Viewport width (px) at and below which the product list switches from
 *  the spec table to cards + a filter sheet. */
export const NARROW_MAX_WIDTH = 700;

const query = `(max-width: ${NARROW_MAX_WIDTH}px)`;

const matches = (): boolean =>
  typeof window !== 'undefined' &&
  typeof window.matchMedia === 'function' &&
  window.matchMedia(query).matches;

/** True while the viewport is phone-width. Tracks rotation / resize. */
export function useIsNarrow(): boolean {
  const [narrow, setNarrow] = useState<boolean>(matches);
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia(query);
    const onChange = () => setNarrow(mq.matches);
    onChange();
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  return narrow;
}
