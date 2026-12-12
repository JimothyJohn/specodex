/**
 * Phone-width cards: pure ordering helpers + the rendered card list.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import MobileProductCards, { orderCardSpecs, specsForProduct } from './MobileProductCards';
import type { AttributeMetadata } from '../types/filters';
import type { Product } from '../types/models';

const spec = (key: string, displayName = key): AttributeMetadata => ({
  key,
  displayName,
  type: 'number',
  applicableTypes: ['motor'],
});
const keys = (xs: readonly AttributeMetadata[]) => xs.map(s => s.key);

describe('orderCardSpecs', () => {
  const a = spec('a'), b = spec('b'), c = spec('c'), d = spec('d');

  it('puts priority specs first, then remaining visible columns in order', () => {
    const { ordered, priorityCount } = orderCardSpecs([a, b, c, d], ['c', 'a']);
    // Priority specs keep column order (their order in `all`), not priorityKeys order.
    expect(keys(ordered)).toEqual(['a', 'c', 'b', 'd']);
    expect(priorityCount).toBe(2);
  });

  it('looks priority keys up in `all`, so a non-visible filtered spec still appears', () => {
    const hidden = spec('hidden');
    const { ordered, priorityCount } = orderCardSpecs([a, b], ['hidden'], [a, b, hidden]);
    expect(keys(ordered)).toEqual(['hidden', 'a', 'b']);
    expect(priorityCount).toBe(1);
  });

  it('ignores priority keys that exist nowhere', () => {
    const { ordered, priorityCount } = orderCardSpecs([a, b], ['nope']);
    expect(keys(ordered)).toEqual(['a', 'b']);
    expect(priorityCount).toBe(0);
  });

  it('never includes manufacturer, even as a priority key or visible column', () => {
    const m = spec('manufacturer');
    const { ordered, priorityCount } = orderCardSpecs([m, a], ['manufacturer'], [m, a]);
    expect(keys(ordered)).toEqual(['a']);
    expect(priorityCount).toBe(0);
  });

  it('never repeats a key (duplicate priority keys, priority also visible)', () => {
    const { ordered } = orderCardSpecs([a, b], ['a', 'a', 'b', 'a']);
    expect(keys(ordered)).toEqual(['a', 'b']);
  });

  it('handles empty input', () => {
    expect(orderCardSpecs([], [])).toEqual({ ordered: [], priorityCount: 0 });
  });

  it('randomised invariants: unique keys, no manufacturer, priority prefix', () => {
    let seed = 12345;
    const rnd = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff);
    const pool = ['manufacturer', 'p', 'q', 'r', 's', 't', 'u'].map(k => spec(k));
    for (let i = 0; i < 200; i++) {
      const visible = pool.filter(() => rnd() < 0.6);
      const all = [...visible, ...pool.filter(p => !visible.includes(p) && rnd() < 0.5)];
      const prio = pool.map(p => p.key).filter(() => rnd() < 0.4);
      const { ordered, priorityCount } = orderCardSpecs(visible, prio, all);
      const ks = keys(ordered);
      expect(new Set(ks).size).toBe(ks.length);
      expect(ks).not.toContain('manufacturer');
      expect(priorityCount).toBeLessThanOrEqual(ks.length);
      const allKeys = new Set(keys(all));
      for (const k of ks.slice(0, priorityCount)) {
        expect(prio).toContain(k);
        expect(allKeys.has(k)).toBe(true);
      }
      for (const k of ks.slice(priorityCount)) expect(keys(visible)).toContain(k);
    }
  });
});

describe('specsForProduct', () => {
  const ordered = ['a', 'b', 'c', 'd', 'e', 'f'].map(k => spec(k));

  it('fills with the first specs the record has values for', () => {
    const rec = { b: 1, d: 2, e: 3, f: 4 };
    expect(keys(specsForProduct(rec, ordered, 0))).toEqual(['b', 'd', 'e', 'f']);
  });

  it('always includes priority specs even with no value, then fills', () => {
    const rec = { c: 1, d: 2, e: 3, f: 4 };
    expect(keys(specsForProduct(rec, ordered, 2))).toEqual(['a', 'b', 'c', 'd']);
  });

  it('treats null, undefined, empty string and empty array as empty', () => {
    const rec = { a: null, b: undefined, c: '', d: [], e: 0, f: false };
    expect(keys(specsForProduct(rec, ordered, 0))).toEqual(['e', 'f']);
  });

  it('caps at limit (default 4) and priority counts toward the cap', () => {
    const full = Object.fromEntries(['a', 'b', 'c', 'd', 'e', 'f'].map(k => [k, 1]));
    expect(specsForProduct(full, ordered, 0)).toHaveLength(4);
    expect(specsForProduct(full, ordered, 0, 2)).toHaveLength(2);
    expect(keys(specsForProduct(full, ordered, 2, 3))).toEqual(['a', 'b', 'c']);
  });

  it('limit <= 0 returns []', () => {
    const full = { a: 1, b: 1 };
    expect(specsForProduct(full, ordered, 1, 0)).toEqual([]);
    expect(specsForProduct(full, ordered, 1, -3)).toEqual([]);
  });

  it('empty record with no priority yields nothing', () => {
    expect(specsForProduct({}, ordered, 0)).toEqual([]);
  });

  it('randomised invariants: never exceeds limit, no repeats, subset of ordered', () => {
    let seed = 99;
    const rnd = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff);
    for (let i = 0; i < 300; i++) {
      const rec: Record<string, unknown> = {};
      for (const s of ordered) if (rnd() < 0.5) rec[s.key] = rnd() < 0.2 ? '' : 1;
      const pc = Math.floor(rnd() * 5);
      const limit = Math.floor(rnd() * 8) - 1;
      const out = keys(specsForProduct(rec, ordered, pc, limit));
      expect(out.length).toBeLessThanOrEqual(Math.max(limit, 0));
      expect(new Set(out).size).toBe(out.length);
      for (const k of out) expect(keys(ordered)).toContain(k);
    }
  });
});

describe('<MobileProductCards />', () => {
  const specs = ['rated_power', 'rated_torque', 'rated_speed', 'weight', 'length', 'width'].map(k =>
    spec(k, k.toUpperCase()),
  );
  const mk = (over: Record<string, unknown>) =>
    ({ product_id: Math.random().toString(), product_type: 'motor', ...over }) as unknown as Product;

  const renderCards = (products: Product[], onOpen = vi.fn(), priorityCount = 0) =>
    render(
      <MobileProductCards
        products={products}
        specs={specs}
        priorityCount={priorityCount}
        unitSystemFor={() => 'metric'}
        onOpen={onOpen}
      />,
    );

  it('renders one .mobile-card per product with part number and manufacturer', () => {
    const { container } = renderCards([
      mk({ part_number: 'ABC-1', manufacturer: 'Acme' }),
      mk({ part_number: 'XYZ-9', manufacturer: 'Globex' }),
    ]);
    expect(container.querySelectorAll('.mobile-card')).toHaveLength(2);
    expect(screen.getByText('ABC-1')).toBeInTheDocument();
    expect(screen.getByText('Acme')).toBeInTheDocument();
    expect(screen.getByText('XYZ-9')).toBeInTheDocument();
    expect(screen.getByText('Globex')).toBeInTheDocument();
  });

  it('shows N/A when the part number is missing', () => {
    renderCards([mk({ manufacturer: 'Acme' })]);
    expect(screen.getByText('N/A')).toBeInTheDocument();
  });

  it('shows at most 4 specs per card', () => {
    const rec: Record<string, unknown> = { part_number: 'P', manufacturer: 'M' };
    for (const s of specs) rec[s.key] = { value: 7, unit: 'W' };
    const { container } = renderCards([mk(rec)]);
    const card = container.querySelector('.mobile-card') as HTMLElement;
    // each spec carries its display name as a label
    const labelsShown = specs.filter(s => card.textContent?.includes(s.displayName));
    expect(labelsShown).toHaveLength(4);
  });

  it('renders nothing for an empty list', () => {
    const { container } = renderCards([]);
    expect(container.querySelectorAll('.mobile-card')).toHaveLength(0);
  });

  it('tapping a card calls onOpen(product, event)', () => {
    const onOpen = vi.fn();
    const p = mk({ part_number: 'TAP-1', manufacturer: 'Acme' });
    const { container } = renderCards([p], onOpen);
    fireEvent.click(container.querySelector('.mobile-card') as HTMLElement);
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(onOpen.mock.calls[0][0]).toBe(p);
    expect(onOpen.mock.calls[0][1]).toBeDefined();
    expect(onOpen.mock.calls[0][1].type).toBe('click');
  });
});
