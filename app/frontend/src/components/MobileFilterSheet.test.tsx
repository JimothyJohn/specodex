/**
 * Phone filter sheet: pure helpers (incl. hostile input) + dialog behaviour.
 */
import { describe, it, expect, vi } from 'vitest';
import { useState } from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import MobileFilterSheet, {
  parseThreshold,
  numericRange,
  isRangeAttribute,
  optionValues,
  buildOptionFilter,
  describeFilter,
} from './MobileFilterSheet';
import type { AttributeMetadata, FilterCriterion, SortConfig } from '../types/filters';
import type { Product } from '../types/models';

const P = (o: Record<string, unknown>) => ({ product_id: String(Math.random()), product_type: 'motor', ...o }) as unknown as Product;

const power: AttributeMetadata = { key: 'rated_power', displayName: 'Rated Power', type: 'object', nested: true, unit: 'W', applicableTypes: ['motor'] };
const series: AttributeMetadata = { key: 'series', displayName: 'Series', type: 'string', applicableTypes: ['motor'] };
const poles: AttributeMetadata = { key: 'poles', displayName: 'Poles', type: 'number', applicableTypes: ['motor'] };
const tags: AttributeMetadata = { key: 'tags', displayName: 'Tags', type: 'array', applicableTypes: ['motor'] };

describe('parseThreshold', () => {
  it.each([
    ['12', 12],
    ['-3.5', -3.5],
    ['.5', 0.5],
    ['1,5', 1.5],
    ['  42  ', 42],
    ['0', 0],
  ])('%j -> %j', (s, n) => {
    expect(parseThreshold(s)).toBe(n);
  });

  it.each(['', '   ', 'abc', '1e5', 'Infinity', '-Infinity', 'NaN', '1.2.3', '--1', '12px', '0x10', '1 2', '+', '-', '.', ','])(
    '%j -> null',
    s => {
      expect(parseThreshold(s)).toBeNull();
    },
  );

  it('is always null or finite for arbitrary strings, and round-trips plain decimals', () => {
    let seed = 7;
    const rnd = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff);
    const alphabet = '0123456789.,-+eE xInfinityNa\t';
    for (let i = 0; i < 500; i++) {
      let s = '';
      const n = Math.floor(rnd() * 10);
      for (let j = 0; j < n; j++) s += alphabet[Math.floor(rnd() * alphabet.length)];
      const r = parseThreshold(s);
      expect(r === null || Number.isFinite(r)).toBe(true);
    }
    for (let i = 0; i < 200; i++) {
      const x = Math.round((rnd() - 0.5) * 2e6) / 100;
      expect(parseThreshold(String(x))).toBe(x);
    }
  });
});

describe('numericRange', () => {
  it('reads {value,unit}, {min,max,unit} midpoints and bare numbers', () => {
    const r = numericRange(
      [P({ rated_power: { value: 100, unit: 'W' } }), P({ rated_power: { min: 200, max: 400, unit: 'W' } }), P({ rated_power: 900 })],
      power,
    );
    expect(r).toMatchObject({ min: 100, max: 900, distinct: 3 });
    expect(r!.unit).toBe('W');
  });

  it('counts distinct values once', () => {
    const r = numericRange([P({ poles: 4 }), P({ poles: 4 }), P({ poles: 6 })], poles);
    expect(r).toMatchObject({ min: 4, max: 6, distinct: 2 });
  });

  it('supports dot paths', () => {
    const attr = { ...power, key: 'rated_power.value' };
    const r = numericRange([P({ rated_power: { value: 5, unit: 'W' } }), P({ rated_power: { value: 9, unit: 'W' } })], attr);
    expect(r).toMatchObject({ min: 5, max: 9 });
  });

  it('ignores non-finite and missing values', () => {
    const r = numericRange(
      [P({ poles: NaN }), P({ poles: Infinity }), P({ poles: -Infinity }), P({}), P({ poles: null }), P({ poles: 'x' }), P({ poles: 3 })],
      poles,
    );
    expect(r).toMatchObject({ min: 3, max: 3, distinct: 1 });
  });

  it('is null when no row has a number, including empty input', () => {
    expect(numericRange([], poles)).toBeNull();
    expect(numericRange([P({ poles: 'a' }), P({})], poles)).toBeNull();
  });
});

describe('isRangeAttribute', () => {
  const range = (distinct: number) => ({ min: 0, max: 1, distinct, unit: '' });
  it('is false when range is null', () => {
    expect(isRangeAttribute(power, null)).toBe(false);
    expect(isRangeAttribute(poles, null)).toBe(false);
  });
  it('is true for object and range types', () => {
    expect(isRangeAttribute(power, range(1))).toBe(true);
    expect(isRangeAttribute({ ...power, type: 'range' }, range(1))).toBe(true);
  });
  it('for number: only above 10 distinct values', () => {
    expect(isRangeAttribute(poles, range(10))).toBe(false);
    expect(isRangeAttribute(poles, range(11))).toBe(true);
  });
});

describe('optionValues / buildOptionFilter', () => {
  it('returns sorted de-duplicated strings', () => {
    const v = optionValues([P({ series: 'B' }), P({ series: 'A' }), P({ series: 'B' }), P({})], series);
    expect(v).toEqual(['A', 'B']);
  });
  it('flattens arrays', () => {
    const v = optionValues([P({ tags: ['x', 'y'] }), P({ tags: ['y', 'a'] })], tags);
    expect(v).toEqual(['a', 'x', 'y']);
  });
  it('de-duplicates numbers', () => {
    const v = optionValues([P({ poles: 4 }), P({ poles: 2 }), P({ poles: 4 })], poles);
    expect([...v].sort()).toEqual([2, 4]);
  });
  it('returns [] for no data', () => {
    expect(optionValues([], series)).toEqual([]);
  });

  it('buildOptionFilter: null for empty, scalar for one, array for several', () => {
    expect(buildOptionFilter(series, [])).toBeNull();
    const one = buildOptionFilter(series, ['A'])!;
    expect(one).toMatchObject({ attribute: 'series', mode: 'include', value: 'A', displayName: 'Series' });
    const many = buildOptionFilter(series, ['A', 'B'])!;
    expect(many.value).toEqual(['A', 'B']);
    expect(buildOptionFilter(poles, [2, 4])!.value).toEqual([2, 4]);
    expect(buildOptionFilter(poles, [4])!.value).toBe(4);
  });
});

describe('describeFilter', () => {
  const f = (o: Partial<FilterCriterion>): FilterCriterion => ({ attribute: 'x', mode: 'include', displayName: 'X', ...o });
  it('is "any" for no filter or a valueless filter', () => {
    expect(describeFilter(null, 'mm')).toBe('any');
    expect(describeFilter(f({}), 'mm')).toBe('any');
  });
  it('formats thresholds with thousands separators and unit', () => {
    expect(describeFilter(f({ operator: '>=', value: 1000 }), 'mm')).toBe('≥ 1,000 mm');
    expect(describeFilter(f({ operator: '<', value: 5 }), 'mm')).toContain('< 5');
  });
  it('says "3 selected" for multi and the value for a single pick', () => {
    expect(describeFilter(f({ value: ['a', 'b', 'c'] }), '')).toBe('3 selected');
    expect(describeFilter(f({ value: 'A' }), '')).toBe('A');
  });
});

describe('<MobileFilterSheet />', () => {
  const products = [
    P({ rated_power: { value: 100, unit: 'W' }, series: 'A', poles: 2, tags: ['x'] }),
    P({ rated_power: { value: 900, unit: 'W' }, series: 'B', poles: 4, tags: ['y'] }),
    P({ rated_power: { value: 500, unit: 'W' }, series: 'B', poles: 4, tags: ['x', 'z'] }),
  ];
  const hiddenAttr: AttributeMetadata = { key: 'brake', displayName: 'Brake Torque', type: 'string', applicableTypes: ['motor'] };
  const visible = [power, series, poles];
  const all = [power, series, poles, tags, hiddenAttr];

  interface Opts {
    open?: boolean;
    onClose?: () => void;
    filters?: FilterCriterion[];
    sorts?: SortConfig[];
    matchCount?: number;
    attrs?: AttributeMetadata[];
    all?: AttributeMetadata[];
    products?: Product[];
  }

  /** Stateful harness: applies the updater the way ProductList does and records state. */
  function mount(o: Opts = {}) {
    const state = { filters: o.filters ?? [], sorts: o.sorts ?? [] };
    const onClose = o.onClose ?? vi.fn();
    function Harness() {
      const [filters, setFilters] = useState<FilterCriterion[]>(state.filters);
      const [sorts, setSorts] = useState<SortConfig[]>(state.sorts);
      state.filters = filters;
      state.sorts = sorts;
      return (
        <MobileFilterSheet
          open={o.open ?? true}
          onClose={onClose}
          attributes={o.attrs ?? visible}
          allAttributes={o.all ?? all}
          products={o.products ?? products}
          filters={filters}
          sorts={sorts}
          matchCount={o.matchCount ?? 3}
          onFiltersChange={u => setFilters(u)}
          onSortsChange={setSorts}
        />
      );
    }
    render(<Harness />);
    return { state, onClose };
  }

  const open = (name: string) => fireEvent.click(screen.getByText(name));

  it('is not rendered when open is false', () => {
    mount({ open: false });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('is a dialog labelled "Filters and sort" listing visible specs only by default', () => {
    mount();
    expect(screen.getByRole('dialog', { name: 'Filters and sort' })).toBeInTheDocument();
    expect(screen.getByText('Rated Power')).toBeInTheDocument();
    expect(screen.getByText('Series')).toBeInTheDocument();
    expect(screen.queryByText('Tags')).not.toBeInTheDocument();
    expect(screen.queryByText('Brake Torque')).not.toBeInTheDocument();
  });

  it('also lists a non-visible spec that has an active filter or sort', () => {
    mount({
      filters: [{ attribute: 'tags', mode: 'include', value: 'x', displayName: 'Tags' }],
      sorts: [{ attribute: 'brake', direction: 'asc', displayName: 'Brake Torque' }],
    });
    expect(screen.getByText('Tags')).toBeInTheDocument();
    expect(screen.getByText('Brake Torque')).toBeInTheDocument();
  });

  it('search reaches every spec, case-insensitively, and reports no match', () => {
    mount();
    const box = screen.getByPlaceholderText('Search all specs…');
    fireEvent.change(box, { target: { value: 'BRAKE' } });
    expect(screen.getByText('Brake Torque')).toBeInTheDocument();
    expect(screen.queryByText('Series')).not.toBeInTheDocument();
    fireEvent.change(box, { target: { value: 'zzzz' } });
    expect(screen.getByText(/No spec matches/)).toBeInTheDocument();
    expect(screen.getByText(/zzzz/)).toBeInTheDocument();
  });

  it('expands one row at a time', () => {
    mount();
    open('Rated Power');
    expect(screen.getByRole('button', { name: /Rated Power/ })).toHaveAttribute('aria-expanded', 'true');
    open('Series');
    expect(screen.getByRole('button', { name: /Series/ })).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('button', { name: /Rated Power/ })).toHaveAttribute('aria-expanded', 'false');
  });

  it('numeric spec: shows catalog range hint and toggle; typing sets, clearing and junk remove the filter', () => {
    const { state } = mount();
    open('Rated Power');
    expect(screen.getByText(/Catalog range 100 – 900 W/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'At least' })).toHaveAttribute('aria-pressed', 'true');
    const box = screen.getByLabelText('Rated Power value');

    fireEvent.change(box, { target: { value: '400' } });
    expect(state.filters).toEqual([
      { attribute: 'rated_power', mode: 'include', operator: '>=', value: 400, displayName: 'Rated Power' },
    ]);

    fireEvent.click(screen.getByRole('button', { name: 'Less than' }));
    expect(state.filters[0]).toMatchObject({ operator: '<', value: 400 });

    fireEvent.change(box, { target: { value: '12px' } });
    expect(state.filters).toEqual([]);

    fireEvent.change(box, { target: { value: '5,5' } });
    expect(state.filters[0]).toMatchObject({ value: 5.5 });
    fireEvent.change(box, { target: { value: '' } });
    expect(state.filters).toEqual([]);
  });

  it('string spec: one button per distinct value; toggling builds scalar / array / none', () => {
    const { state } = mount();
    open('Series');
    expect(screen.getByRole('button', { name: 'A' })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'B' })).toHaveLength(1);

    fireEvent.click(screen.getByRole('button', { name: 'A' }));
    expect(state.filters).toHaveLength(1);
    expect(state.filters[0]).toMatchObject({ attribute: 'series', mode: 'include', value: 'A', displayName: 'Series' });

    fireEvent.click(screen.getByRole('button', { name: 'B' }));
    expect(state.filters[0].value).toEqual(['A', 'B']);

    fireEvent.click(screen.getByRole('button', { name: 'A' }));
    expect(state.filters[0].value).toBe('B');

    fireEvent.click(screen.getByRole('button', { name: 'B' }));
    expect(state.filters).toEqual([]);
  });

  it('small-discrete number spec offers value buttons, not a threshold box', () => {
    mount();
    open('Poles');
    expect(screen.getByRole('button', { name: '2' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '4' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Poles value')).not.toBeInTheDocument();
  });

  it('more than 12 distinct values adds a per-spec search box', () => {
    const many = Array.from({ length: 13 }, (_, i) => P({ series: `S${String(i).padStart(2, '0')}` }));
    mount({ products: many });
    open('Series');
    const before = screen.getAllByRole('textbox').length;
    expect(before).toBeGreaterThanOrEqual(2); // spec search + option search
  });

  it('12 or fewer distinct values has no per-spec search box', () => {
    const few = Array.from({ length: 12 }, (_, i) => P({ series: `S${i}` }));
    mount({ products: few });
    open('Series');
    expect(screen.getAllByRole('textbox')).toHaveLength(1); // only the sheet-wide search
  });

  it('sort buttons set one sort; tapping the active one clears; a new spec replaces it', () => {
    const { state } = mount();
    open('Rated Power');
    fireEvent.click(screen.getByRole('button', { name: 'Sort ↑' }));
    expect(state.sorts).toEqual([{ attribute: 'rated_power', direction: 'asc', displayName: 'Rated Power' }]);
    fireEvent.click(screen.getByRole('button', { name: 'Sort ↓' }));
    expect(state.sorts).toEqual([{ attribute: 'rated_power', direction: 'desc', displayName: 'Rated Power' }]);
    open('Series');
    fireEvent.click(screen.getByRole('button', { name: 'Sort ↑' }));
    expect(state.sorts).toHaveLength(1);
    expect(state.sorts[0]).toMatchObject({ attribute: 'series', direction: 'asc' });
    fireEvent.click(screen.getByRole('button', { name: 'Sort ↑' }));
    expect(state.sorts).toEqual([]);
  });

  it('per-spec Clear removes only that spec filter', () => {
    const { state } = mount({
      filters: [
        { attribute: 'series', mode: 'include', value: 'A', displayName: 'Series' },
        { attribute: 'poles', mode: 'include', value: 4, displayName: 'Poles' },
      ],
    });
    open('Series');
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    expect(state.filters.map(f => f.attribute)).toEqual(['poles']);
  });

  it('"Clear all" is disabled when nothing is active, and empties filters and sorts otherwise', () => {
    const idle = mount();
    expect(screen.getByRole('button', { name: 'Clear all' })).toBeDisabled();
    idle.state.filters = [];
  });

  it('"Clear all" empties filters and sorts', () => {
    const { state } = mount({
      filters: [{ attribute: 'series', mode: 'include', value: 'A', displayName: 'Series' }],
      sorts: [{ attribute: 'poles', direction: 'desc', displayName: 'Poles' }],
    });
    const btn = screen.getByRole('button', { name: 'Clear all' });
    expect(btn).toBeEnabled();
    fireEvent.click(btn);
    expect(state.filters).toEqual([]);
    expect(state.sorts).toEqual([]);
  });

  it('"Show N results" uses singular for 1, separators for thousands, and closes the sheet', () => {
    const one = mount({ matchCount: 1 });
    const btn = screen.getByRole('button', { name: 'Show 1 result' });
    fireEvent.click(btn);
    expect(one.onClose).toHaveBeenCalledTimes(1);
  });

  it('formats thousands in the apply button', () => {
    mount({ matchCount: 13010 });
    expect(screen.getByRole('button', { name: 'Show 13,010 results' })).toBeInTheDocument();
  });

  it('Escape closes the sheet', () => {
    const { onClose } = mount();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalled();
  });
});
