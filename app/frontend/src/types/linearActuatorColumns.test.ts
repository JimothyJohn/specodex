/**
 * Contract: default (first-paint) column order for product type
 * `linear_actuator` in the results table. Runs the same pipeline as
 * ProductList: merge(static, derived) -> orderColumnAttributes ->
 * computeVisibleColumnAttributes (cap 10 cozy / 16 compact, fill rates).
 */
import { describe, it, expect } from 'vitest';
import {
  getAttributesForType,
  deriveAttributesFromRecords,
  mergeAttributesByKey,
  orderColumnAttributes,
  DERIVATION_EXCLUDED_KEYS,
} from './filters';
import { computeVisibleColumnAttributes, computeFillRates } from './columnOrder';

const TYPE = 'linear_actuator' as any;
const LEAD = [
  'stroke',
  'max_work_load',
  'max_push_force',
  'max_acceleration',
  'positioning_repeatability',
  'operating_temp',
];
const LABELS: Record<string, string> = {
  stroke: 'Stroke',
  max_work_load: 'Payload',
  max_push_force: 'Thrust',
  max_acceleration: 'Acceleration',
  positioning_repeatability: 'Repeatability',
  operating_temp: 'Ambient Temperature',
};
const GUIDE = [
  'max_linear_speed',
  'dynamic_load_rating',
  'static_load_rating',
  'static_allowable_moment_pitching',
  'static_allowable_moment_yawing',
  'static_allowable_moment_rolling',
];

const visible = (records: any[], cap = 10) => {
  const merged = mergeAttributesByKey(
    getAttributesForType(TYPE),
    deriveAttributesFromRecords(records, TYPE),
  );
  const cols = orderColumnAttributes(
    merged.filter(a => !DERIVATION_EXCLUDED_KEYS.has(a.key) && a.key !== 'part_number'),
    TYPE,
  );
  const rates = computeFillRates(records, cols.map(a => a.key));
  return computeVisibleColumnAttributes(cols, [], [], cap, rates);
};
const keys = (v: { key: string }[]) => v.map(a => a.key);

const row = (i: number, over: Record<string, unknown> = {}) => ({
  product_id: `p${i}`,
  product_type: 'linear_actuator',
  manufacturer: 'TOYO',
  part_number: `TY-${i}`,
  stroke: { value: 100 + i, unit: 'mm' },
  max_work_load: { value: 5 + i, unit: 'kg' },
  max_push_force: { value: 100 + i, unit: 'N' },
  max_acceleration: i % 2 ? { value: 0.3, unit: 'G' } : { value: 10, unit: 'm/s2' },
  positioning_repeatability: { value: 0.01, unit: 'mm' },
  operating_temp: { min: 0, max: 40, unit: '°C' },
  max_linear_speed: { value: 500, unit: 'mm/s' },
  dynamic_load_rating: { value: 3000, unit: 'N' },
  static_load_rating: { value: 5000, unit: 'N' },
  static_allowable_moment_pitching: { value: 20, unit: 'Nm' },
  static_allowable_moment_yawing: { value: 20, unit: 'Nm' },
  static_allowable_moment_rolling: { value: 30, unit: 'Nm' },
  lead_screw_pitch: { value: 10, unit: 'mm' },
  screw_diameter: { value: 12, unit: 'mm' },
  rated_power: { value: 100, unit: 'W' },
  ...over,
});
const full = (n = 20) => Array.from({ length: n }, (_, i) => row(i));

describe('linear_actuator default columns', () => {
  it('cozy: manufacturer then the six lead columns in order', () => {
    const v = visible(full());
    expect(keys(v).slice(0, 7)).toEqual(['manufacturer', ...LEAD]);
    for (const a of v.slice(1, 7)) expect(a.displayName).toBe(LABELS[a.key]);
  });

  it('compact (cap 16): same lead, guide/moment columns follow environment', () => {
    const k = keys(visible(full(), 16));
    expect(k.slice(0, 7)).toEqual(['manufacturer', ...LEAD]);
    const envIdx = k.indexOf('operating_temp');
    for (const g of GUIDE.filter(x => k.includes(x))) expect(k.indexOf(g)).toBeGreaterThan(envIdx);
    expect(k.filter(x => GUIDE.includes(x)).length).toBeGreaterThan(0);
  });

  it('guide columns sort after environment in the ordered list', () => {
    const merged = mergeAttributesByKey(getAttributesForType(TYPE), deriveAttributesFromRecords(full(), TYPE));
    const k = keys(orderColumnAttributes(merged, TYPE));
    const envIdx = k.indexOf('operating_temp');
    expect(envIdx).toBeGreaterThan(-1);
    for (const g of GUIDE) expect(k.indexOf(g)).toBeGreaterThan(envIdx);
  });

  it('sparse thrust/temperature (~40%) keep their slots', () => {
    const recs = full(20).map((r, i) => {
      const o: any = { ...r };
      if (i % 5 >= 2) delete o.max_push_force; // 40% filled
      if (i % 5 >= 2) delete o.operating_temp; // 40% filled
      return o;
    });
    expect(keys(visible(recs)).slice(0, 7)).toEqual(['manufacturer', ...LEAD]);
  });

  it('very sparse (~30%) thrust/temperature still keep their slots', () => {
    const recs = full(20).map((r, i) => {
      const o: any = { ...r };
      if (i >= 6) {
        delete o.max_push_force;
        delete o.operating_temp;
      }
      return o;
    });
    expect(keys(visible(recs)).slice(0, 7)).toEqual(['manufacturer', ...LEAD]);
  });

  it('competing populated unit fields do not displace the lead', () => {
    const recs = full(20).map(r => ({
      ...r,
      holding_force: { value: 1, unit: 'N' },
      backlash: { value: 0.1, unit: 'mm' },
      rotor_inertia: { value: 1, unit: 'kg·cm²' },
      rated_voltage: { min: 24, max: 48, unit: 'V' },
    }));
    expect(keys(visible(recs)).slice(0, 7)).toEqual(['manufacturer', ...LEAD]);
  });

  it('empty record list: lead columns still first and intact', () => {
    const v = visible([]);
    expect(keys(v).slice(0, 7)).toEqual(['manufacturer', ...LEAD]);
  });

  it('null / placeholder values do not break or reorder the lead', () => {
    const recs = full(10).map((r, i) => ({
      ...r,
      stroke: i % 2 ? null : r.stroke,
      max_push_force: i % 3 ? 'N/A' : r.max_push_force,
      operating_temp: i % 4 ? { min: null, max: null, unit: '°C' } : r.operating_temp,
      positioning_repeatability: undefined,
      series: 'null',
    }));
    expect(() => visible(recs)).not.toThrow();
    const k = keys(visible(recs));
    expect(k[0]).toBe('manufacturer');
    expect(k.filter(x => LEAD.includes(x))).toEqual(
      LEAD.filter(x => k.includes(x)),
    );
    expect(k.indexOf('stroke')).toBe(1);
    expect(k.indexOf('max_work_load')).toBeLessThan(k.indexOf('max_push_force') === -1 ? 99 : k.indexOf('max_push_force'));
  });

  it('commercial / bookkeeping keys never appear or reorder the lead', () => {
    const recs = full(10).map(r => ({
      ...r,
      msrp: { value: 99, unit: 'USD' },
      lead_time: { value: 4, unit: 'weeks' },
      warranty: { value: 12, unit: 'months' },
      datasheet_url: 'https://x/y.pdf',
      pages: [1, 2],
    }));
    const k = keys(visible(recs));
    expect(k.slice(0, 7)).toEqual(['manufacturer', ...LEAD]);
    for (const bad of ['msrp', 'lead_time', 'warranty', 'datasheet_url', 'pages', 'part_number']) {
      expect(k).not.toContain(bad);
    }
  });

  it('other product types are unaffected by the linear_actuator lead', () => {
    const merged = mergeAttributesByKey(getAttributesForType('motor' as any), []);
    const k = keys(orderColumnAttributes(merged, 'motor' as any));
    expect(k.indexOf('stroke')).toBe(-1);
  });
});
