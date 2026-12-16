/**
 * Series rollup grouping contract (todo/ACTUATOR_OPTIONS.md P1).
 *
 * Pure grouping of product rows by (manufacturer, series), plus the
 * invariant that matters: a series matches a filter set only when ONE
 * variant meets every filter (composition with applyFilters).
 *
 * fast-check is not a dependency of this workspace, so the invariants are
 * checked over a seeded, deterministic pseudo-random corpus instead.
 */
import { describe, it, expect } from 'vitest';
import { SERIES_GROUPED_TYPES, groupBySeries } from './seriesGroups';
import { applyFilters } from '../types/filters';
import type { FilterCriterion } from '../types/filters';
import type { Product } from '../types/models';

type Row = { product_id: string; manufacturer?: string | null; series?: string | null };
const r = (product_id: string, manufacturer: string | null | undefined, series: string | null | undefined): Row => ({
  product_id,
  manufacturer,
  series,
});
const ids = (rows: readonly { product_id: string }[]) => rows.map((x) => x.product_id);

describe('SERIES_GROUPED_TYPES', () => {
  it('is exactly linear_actuator and electric_cylinder', () => {
    expect([...SERIES_GROUPED_TYPES].sort()).toEqual(['electric_cylinder', 'linear_actuator']);
    expect(SERIES_GROUPED_TYPES.has('motor')).toBe(false);
  });
});

describe('groupBySeries', () => {
  it('returns [] for no rows', () => {
    expect(groupBySeries([])).toEqual([]);
  });

  it('groups rows sharing (manufacturer, series), keeping variant input order', () => {
    const rows = [r('a', 'IAI', 'RCP6'), r('b', 'IAI', 'RCP6'), r('c', 'IAI', 'RCP6')];
    const g = groupBySeries(rows);
    expect(g).toHaveLength(1);
    expect(g[0].manufacturer).toBe('IAI');
    expect(g[0].series).toBe('RCP6');
    expect(ids(g[0].variants)).toEqual(['a', 'b', 'c']);
  });

  it('same series name under two manufacturers gives two groups', () => {
    const g = groupBySeries([r('a', 'IAI', 'S1'), r('b', 'Tolomatic', 'S1'), r('c', 'IAI', 'S1')]);
    expect(g).toHaveLength(2);
    expect(g.map((x) => x.manufacturer)).toEqual(['IAI', 'Tolomatic']);
    expect(ids(g[0].variants)).toEqual(['a', 'c']);
    expect(ids(g[1].variants)).toEqual(['b']);
  });

  it('trims manufacturer and series before matching', () => {
    const g = groupBySeries([r('a', 'IAI', 'RCP6'), r('b', '  IAI ', ' RCP6  ')]);
    expect(g).toHaveLength(1);
    expect(ids(g[0].variants)).toEqual(['a', 'b']);
    expect(g[0].series).toBe('RCP6');
    expect(g[0].manufacturer).toBe('IAI');
  });

  it('matching is case-sensitive', () => {
    expect(groupBySeries([r('a', 'IAI', 'rcp6'), r('b', 'IAI', 'RCP6')])).toHaveLength(2);
    expect(groupBySeries([r('a', 'IAI', 'RCP6'), r('b', 'iai', 'RCP6')])).toHaveLength(2);
  });

  it.each([
    ['undefined', undefined],
    ['null', null],
    ['empty', ''],
    ['whitespace', '   \t '],
  ])('a row with %s series is its own singleton group with series null', (_n, series) => {
    const g = groupBySeries([r('a', 'TOYO', series as string | null | undefined)]);
    expect(g).toHaveLength(1);
    expect(g[0].series).toBeNull();
    expect(ids(g[0].variants)).toEqual(['a']);
  });

  it('series-less rows never merge with each other, even for the same manufacturer', () => {
    const g = groupBySeries([r('a', 'TOYO', null), r('b', 'TOYO', ''), r('c', 'TOYO', '  '), r('d', 'TOYO', undefined)]);
    expect(g).toHaveLength(4);
    g.forEach((x) => expect(x.variants).toHaveLength(1));
  });

  it('a series-less row does not join a real series of the same manufacturer', () => {
    const g = groupBySeries([r('a', 'TOYO', 'X'), r('b', 'TOYO', null), r('c', 'TOYO', 'X')]);
    expect(g).toHaveLength(2);
    expect(ids(g[0].variants)).toEqual(['a', 'c']);
    expect(g[1].series).toBeNull();
  });

  it('orders groups by the first row of each group', () => {
    const g = groupBySeries([r('1', 'M', 'B'), r('2', 'M', 'A'), r('3', 'M', 'B'), r('4', 'M', null), r('5', 'M', 'A')]);
    expect(g.map((x) => ids(x.variants))).toEqual([['1', '3'], ['2', '5'], ['4']]);
  });

  it('does not mutate its input', () => {
    const rows = [r('a', 'M', 'S'), r('b', 'M', ' S '), r('c', 'N', null)];
    const snapshot = JSON.parse(JSON.stringify(rows));
    const frozen = Object.freeze(rows.map((x) => Object.freeze({ ...x })));
    groupBySeries(frozen);
    expect(JSON.parse(JSON.stringify(rows))).toEqual(snapshot);
  });

  it('keeps extra row fields intact (variants are the original rows)', () => {
    const row = { ...r('a', 'M', 'S'), speed: 5 };
    const g = groupBySeries([row]);
    expect(g[0].variants[0]).toBe(row);
  });
});

describe('groupBySeries invariants over a seeded corpus', () => {
  // Small deterministic LCG; no Math.random.
  function corpus(seed: number, n: number): Row[] {
    let s = seed >>> 0;
    const next = (k: number) => {
      s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
      return s % k;
    };
    const mans = ['IAI', 'Tolomatic', ' IAI', 'TOYO', null, undefined];
    const series = ['A', 'B', 'a', ' A ', 'C', '', '  ', null, undefined];
    return Array.from({ length: n }, (_, i) => r(`p${i}`, mans[next(mans.length)], series[next(series.length)]));
  }

  const seeds = Array.from({ length: 60 }, (_, i) => i + 1);

  it.each(seeds)('seed %i: conservation, order, key uniqueness, determinism', (seed) => {
    const rows = corpus(seed, (seed * 7) % 40);
    const g = groupBySeries(rows);

    // conservation
    const flat = g.flatMap((x) => ids(x.variants));
    expect(flat).toHaveLength(rows.length);
    expect([...flat].sort()).toEqual(ids(rows).sort());
    expect(new Set(flat).size).toBe(flat.length);
    g.forEach((x) => expect(x.variants.length).toBeGreaterThan(0));

    // variants keep input order
    const pos = new Map(rows.map((x, i) => [x.product_id, i]));
    g.forEach((x) => {
      const p = x.variants.map((v) => pos.get(v.product_id)!);
      expect(p).toEqual([...p].sort((a, b) => a - b));
    });
    // groups ordered by first row
    const firsts = g.map((x) => pos.get(x.variants[0].product_id)!);
    expect(firsts).toEqual([...firsts].sort((a, b) => a - b));

    // keys unique + deterministic
    const keys = g.map((x) => x.key);
    expect(new Set(keys).size).toBe(keys.length);
    expect(groupBySeries(rows).map((x) => x.key)).toEqual(keys);

    // every non-null-series group is homogeneous in trimmed (manufacturer, series)
    g.forEach((x) => {
      if (x.series === null) {
        expect(x.variants).toHaveLength(1);
        return;
      }
      x.variants.forEach((v) => {
        expect((v.series ?? '').trim()).toBe(x.series);
        expect((v.manufacturer ?? '').trim()).toBe((x.manufacturer ?? '').trim());
      });
    });

    // idempotent under re-grouping the flattened variants
    expect(groupBySeries(g.flatMap((x) => x.variants)).map((x) => ids(x.variants))).toEqual(
      g.map((x) => ids(x.variants)),
    );
  });
});

describe('series match requires ONE variant to meet every filter', () => {
  const mk = (id: string, speed: number, force: number) =>
    ({
      product_id: id,
      product_type: 'linear_actuator',
      manufacturer: 'IAI',
      series: 'RCP6',
      part_number: id,
      max_linear_speed: { value: speed, unit: 'mm/s' },
      max_push_force: { value: force, unit: 'N' },
    }) as unknown as Product;
  const A = mk('A', 400, 50);
  const B = mk('B', 200, 150);
  const inc = (attribute: string, value: number): FilterCriterion => ({
    attribute: `${attribute}.value`,
    mode: 'include',
    value,
    operator: '>=',
    displayName: attribute,
  });

  it('speed>=300 AND force>=100 met only across variants: no group', () => {
    const out = groupBySeries(applyFilters([A, B], [inc('max_linear_speed', 300), inc('max_push_force', 100)]));
    expect(out).toEqual([]);
  });

  it('speed>=300 alone: one group containing only A', () => {
    const out = groupBySeries(applyFilters([A, B], [inc('max_linear_speed', 300)]));
    expect(out).toHaveLength(1);
    expect(ids(out[0].variants)).toEqual(['A']);
  });

  it('a third variant meeting both keeps the series, alone', () => {
    const C = mk('C', 500, 200);
    const out = groupBySeries(applyFilters([A, B, C], [inc('max_linear_speed', 300), inc('max_push_force', 100)]));
    expect(out).toHaveLength(1);
    expect(ids(out[0].variants)).toEqual(['C']);
  });
});
