import { describe, it, expect, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useIsNarrow } from './useIsNarrow';

const original = window.matchMedia;
afterEach(() => {
  Object.defineProperty(window, 'matchMedia', { writable: true, configurable: true, value: original });
});

function installMatchMedia(initial: boolean) {
  const listeners = new Set<(e: { matches: boolean }) => void>();
  const queries: string[] = [];
  let matches = initial;
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: (q: string) => {
      queries.push(q);
      return {
        get matches() { return matches; },
        media: q,
        addEventListener: (_: string, l: (e: { matches: boolean }) => void) => listeners.add(l),
        removeEventListener: (_: string, l: (e: { matches: boolean }) => void) => listeners.delete(l),
        addListener: (l: (e: { matches: boolean }) => void) => listeners.add(l),
        removeListener: (l: (e: { matches: boolean }) => void) => listeners.delete(l),
        dispatchEvent: () => true,
      };
    },
  });
  return {
    queries,
    set(v: boolean) {
      matches = v;
      listeners.forEach(l => l({ matches: v }));
    },
    count: () => listeners.size,
  };
}

describe('useIsNarrow', () => {
  it('queries (max-width: 700px)', () => {
    const mm = installMatchMedia(true);
    renderHook(() => useIsNarrow());
    expect(mm.queries).toContain('(max-width: 700px)');
  });

  it('reflects the initial match', () => {
    installMatchMedia(true);
    expect(renderHook(() => useIsNarrow()).result.current).toBe(true);
    installMatchMedia(false);
    expect(renderHook(() => useIsNarrow()).result.current).toBe(false);
  });

  it('follows change events in both directions', () => {
    const mm = installMatchMedia(false);
    const { result } = renderHook(() => useIsNarrow());
    expect(result.current).toBe(false);
    act(() => mm.set(true));
    expect(result.current).toBe(true);
    act(() => mm.set(false));
    expect(result.current).toBe(false);
  });

  it('stops listening on unmount', () => {
    const mm = installMatchMedia(false);
    const { unmount } = renderHook(() => useIsNarrow());
    unmount();
    expect(mm.count()).toBe(0);
  });

  it('returns false (does not throw) when matchMedia is missing', () => {
    Object.defineProperty(window, 'matchMedia', { writable: true, configurable: true, value: undefined });
    expect(renderHook(() => useIsNarrow()).result.current).toBe(false);
  });
});
