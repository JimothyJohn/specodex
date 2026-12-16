/**
 * Series rollup for configurable actuators (todo/ACTUATOR_OPTIONS.md P1).
 *
 * Rows stay orderable variants (lead changes speed and force), so the
 * rollup groups rows that have ALREADY been filtered: a series shows up
 * only when at least one of its variants meets every active filter, and
 * a set of filters met only across different variants matches nothing.
 */

/** Product types whose results view opens collapsed by series. */
export const SERIES_GROUPED_TYPES: ReadonlySet<string> = new Set([
  'linear_actuator',
  'electric_cylinder',
]);

export interface SeriesGroup<T> {
  key: string;
  manufacturer: string | null;
  series: string | null;
  variants: T[];
}

const clean = (s: string | null | undefined): string | null => {
  if (typeof s !== 'string') return null;
  const t = s.trim();
  return t === '' ? null : t;
};

/**
 * Group rows by (manufacturer, series). Group order follows each group's
 * first row and variants keep input order, so an upstream sort carries
 * through. Rows without a series are singletons.
 */
export function groupBySeries<
  T extends { product_id: string; manufacturer?: string | null; series?: string | null },
>(rows: readonly T[]): SeriesGroup<T>[] {
  const groups: SeriesGroup<T>[] = [];
  const byKey = new Map<string, SeriesGroup<T>>();
  for (const row of rows) {
    const manufacturer = clean(row.manufacturer);
    const series = clean(row.series);
    if (series === null) {
      // `\u0001` can't appear in a JSON-encoded key, so singleton keys
      // never collide with series keys.
      groups.push({ key: `\u0001row:${row.product_id}:${groups.length}`, manufacturer, series, variants: [row] });
      continue;
    }
    const key = JSON.stringify([manufacturer, series]);
    let g = byKey.get(key);
    if (!g) {
      g = { key, manufacturer, series, variants: [] };
      byKey.set(key, g);
      groups.push(g);
    }
    g.variants.push(row);
  }
  return groups;
}
