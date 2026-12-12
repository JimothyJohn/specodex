/**
 * Phone-width filter + sort surface. On a desktop the filter controls live
 * in the spec table's column headers; cards have no headers, so the same
 * `FilterCriterion` / `SortConfig` state is edited here in a full-screen
 * sheet instead. One spec row is expanded at a time.
 */
import { useEffect, useMemo, useState } from 'react';
import type { Product } from '../types/models';
import {
  applyFilters,
  type AttributeMetadata,
  type ComparisonOperator,
  type FilterCriterion,
  type FilterValue,
  type SortConfig,
} from '../types/filters';
import { formatNumber } from '../utils/formatting';
import './MobileFilterSheet.css';

/** Above this many distinct values an option list gets its own search box. */
const OPTION_SEARCH_THRESHOLD = 12;
/** Distinct-value count above which a bare number is a range, not a pick list
 *  (same rule as the desktop column header). */
const NUMERIC_DISTINCT_THRESHOLD = 10;

const getPath = (obj: unknown, path: string): unknown => {
  let v: unknown = obj;
  for (const part of path.split('.')) {
    if (v === null || v === undefined || typeof v !== 'object') return undefined;
    v = (v as Record<string, unknown>)[part];
  }
  return v;
};

const toNumber = (val: unknown): number | null => {
  if (typeof val === 'number') return Number.isFinite(val) ? val : null;
  if (val && typeof val === 'object') {
    const o = val as { value?: unknown; min?: unknown; max?: unknown };
    if (typeof o.value === 'number') return o.value;
    if (typeof o.min === 'number' && typeof o.max === 'number') return (o.min + o.max) / 2;
  }
  return null;
};

const unitOf = (val: unknown): string | null => {
  if (val && typeof val === 'object' && 'unit' in val) {
    const u = (val as { unit?: unknown }).unit;
    if (typeof u === 'string') return u;
  }
  return null;
};

export interface NumericRange {
  min: number;
  max: number;
  distinct: number;
  unit: string;
}

/** Numeric span of one attribute over `products`; null when no row has a number. */
export function numericRange(products: readonly Product[], attribute: AttributeMetadata): NumericRange | null {
  let min = Infinity;
  let max = -Infinity;
  let unit: string | null = null;
  const seen = new Set<number>();
  for (const p of products) {
    const raw = getPath(p, attribute.key);
    const n = toNumber(raw);
    if (n === null) continue;
    if (n < min) min = n;
    if (n > max) max = n;
    seen.add(n);
    if (!unit) unit = unitOf(raw);
  }
  if (seen.size === 0) return null;
  return { min, max, distinct: seen.size, unit: unit ?? attribute.unit ?? '' };
}

/** True when the attribute is filtered with a threshold instead of a pick list. */
export function isRangeAttribute(attribute: AttributeMetadata, range: NumericRange | null): boolean {
  if (!range) return false;
  return (
    attribute.type === 'object' ||
    attribute.type === 'range' ||
    (attribute.type === 'number' && range.distinct > NUMERIC_DISTINCT_THRESHOLD)
  );
}

/** Distinct selectable values of a string / number / array attribute. */
export function optionValues(products: readonly Product[], attribute: AttributeMetadata): Array<string | number> {
  const seen = new Set<string>();
  const out: Array<string | number> = [];
  const push = (v: unknown) => {
    if (typeof v !== 'string' && typeof v !== 'number') return;
    if (v === '') return;
    const key = String(v);
    if (seen.has(key)) return;
    seen.add(key);
    out.push(v);
  };
  for (const p of products) {
    const raw = getPath(p, attribute.key);
    if (raw === null || raw === undefined) continue;
    if (Array.isArray(raw)) raw.forEach(push);
    else push(raw);
  }
  out.sort((a, b) =>
    typeof a === 'number' && typeof b === 'number'
      ? a - b
      : String(a).localeCompare(String(b), undefined, { numeric: true }),
  );
  return out;
}

/** Filter for a set of picked option values; null clears the filter. */
export function buildOptionFilter(
  attribute: AttributeMetadata,
  values: ReadonlyArray<string | number>,
): FilterCriterion | null {
  if (values.length === 0) return null;
  let value: FilterValue;
  if (values.length === 1) value = values[0];
  else if (typeof values[0] === 'number') value = values.filter((v): v is number => typeof v === 'number');
  else value = values.map(String);
  return { attribute: attribute.key, mode: 'include', operator: '=', value, displayName: attribute.displayName };
}

/**
 * Parse what the user typed into a threshold box. Accepts a plain decimal
 * (comma or dot); anything else — empty, text, Infinity, NaN — is "no value".
 */
export function parseThreshold(text: string): number | null {
  const trimmed = text.trim().replace(',', '.');
  if (!/^-?(\d+\.?\d*|\.\d+)$/.test(trimmed)) return null;
  const n = Number(trimmed);
  return Number.isFinite(n) ? n : null;
}

const selectedOptions = (filter: FilterCriterion | null): string[] => {
  if (!filter || filter.value === undefined || filter.value === null) return [];
  if (Array.isArray(filter.value)) return filter.value.map(String);
  if (typeof filter.value === 'string' || typeof filter.value === 'number') return [String(filter.value)];
  return [];
};

const hasValue = (f: FilterCriterion | null): boolean =>
  !!f && f.value !== undefined && f.value !== null && f.value !== '' && !(Array.isArray(f.value) && f.value.length === 0);

/** One-line summary of a filter for the collapsed row. */
export function describeFilter(filter: FilterCriterion | null, unit: string): string {
  if (!hasValue(filter) || !filter) return 'any';
  if (Array.isArray(filter.value)) {
    return filter.value.length === 1 ? String(filter.value[0]) : `${filter.value.length} selected`;
  }
  if (typeof filter.value === 'number' && filter.operator && filter.operator !== '=') {
    const op = filter.operator === '>=' ? '≥' : filter.operator === '<=' ? '≤' : filter.operator;
    // Grouped like the toolbar's filter chips ("≥ 1,000 mm"); formatNumber
    // skips grouping below 10k because it also formats comma-joined lists.
    const shown = filter.value.toLocaleString('en-US', { maximumFractionDigits: 3 });
    return `${op} ${shown}${unit ? ` ${unit}` : ''}`;
  }
  return String(filter.value);
}

interface MobileFilterSheetProps {
  open: boolean;
  onClose: () => void;
  /** Specs listed when the search box is empty (the table's visible columns). */
  attributes: readonly AttributeMetadata[];
  /** Every spec of the type; the search box reaches all of them. */
  allAttributes: readonly AttributeMetadata[];
  /** Unfiltered rows: anchors ranges and option lists. */
  products: readonly Product[];
  filters: FilterCriterion[];
  sorts: SortConfig[];
  matchCount: number;
  onFiltersChange: (update: (prev: FilterCriterion[]) => FilterCriterion[]) => void;
  onSortsChange: (next: SortConfig[]) => void;
}

const OPERATORS: Array<{ op: ComparisonOperator; label: string; text: string }> = [
  { op: '>=', label: 'At least', text: '≥' },
  { op: '<', label: 'Less than', text: '<' },
];

export default function MobileFilterSheet({
  open,
  onClose,
  attributes,
  allAttributes,
  products,
  filters,
  sorts,
  matchCount,
  onFiltersChange,
  onSortsChange,
}: MobileFilterSheetProps) {
  const [expanded, setExpanded] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [optionSearch, setOptionSearch] = useState('');
  const [draft, setDraft] = useState('');

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const filterFor = (key: string): FilterCriterion | null =>
    filters.find(f => f.attribute === key) ?? null;

  const listed = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (q) return allAttributes.filter(a => a.displayName.toLowerCase().includes(q));
    // Default list: the visible columns, plus anything already constrained
    // or sorted so an active rule is never hidden from the sheet.
    const keys = new Set(attributes.map(a => a.key));
    const active = allAttributes.filter(
      a =>
        !keys.has(a.key) &&
        (filters.some(f => f.attribute === a.key && hasValue(f)) || sorts.some(s => s.attribute === a.key)),
    );
    return [...active, ...attributes];
  }, [search, attributes, allAttributes, filters, sorts]);

  const expandedAttr = expanded ? allAttributes.find(a => a.key === expanded) ?? null : null;
  const expandedRange = useMemo(
    () => (expandedAttr ? numericRange(products, expandedAttr) : null),
    [expandedAttr, products],
  );
  const expandedIsRange = expandedAttr ? isRangeAttribute(expandedAttr, expandedRange) : false;
  const expandedOptions = useMemo(() => {
    if (!expandedAttr || expandedIsRange) return [];
    // Narrow by every other active filter so dead-end choices don't show.
    const others = filters.filter(f => f.attribute !== expandedAttr.key);
    const source = others.length === 0 ? products : applyFilters(products as Product[], others);
    return optionValues(source, expandedAttr);
  }, [expandedAttr, expandedIsRange, filters, products]);

  if (!open) return null;

  const toggleRow = (attr: AttributeMetadata) => {
    if (expanded === attr.key) {
      setExpanded(null);
      return;
    }
    const f = filterFor(attr.key);
    setDraft(typeof f?.value === 'number' ? String(f.value) : '');
    setOptionSearch('');
    setExpanded(attr.key);
  };

  const replaceFilter = (attr: AttributeMetadata, next: FilterCriterion | null) => {
    onFiltersChange(prev => {
      const rest = prev.filter(f => f.attribute !== attr.key);
      return next ? [...rest, next] : rest;
    });
  };

  const setThreshold = (attr: AttributeMetadata, text: string, operator: ComparisonOperator) => {
    const value = parseThreshold(text);
    replaceFilter(
      attr,
      value === null
        ? null
        : { attribute: attr.key, mode: 'include', operator, value, displayName: attr.displayName },
    );
  };

  const toggleOption = (attr: AttributeMetadata, option: string | number) => {
    const current = new Set(selectedOptions(filterFor(attr.key)));
    const key = String(option);
    if (current.has(key)) current.delete(key);
    else current.add(key);
    const values = expandedOptions.filter(o => current.has(String(o)));
    replaceFilter(attr, buildOptionFilter(attr, values));
  };

  const sortFor = (key: string): SortConfig | null => sorts.find(s => s.attribute === key) ?? null;
  const setSort = (attr: AttributeMetadata, direction: 'asc' | 'desc') => {
    const current = sortFor(attr.key);
    // One sort at a time on a phone: tapping the active direction clears it.
    onSortsChange(
      current?.direction === direction ? [] : [{ attribute: attr.key, direction, displayName: attr.displayName }],
    );
  };

  const activeCount = filters.filter(hasValue).length + sorts.length;

  return (
    <div className="mobile-sheet" role="dialog" aria-modal="true" aria-label="Filters and sort">
      <div className="mobile-sheet-head">
        <span className="mobile-sheet-title">Filter &amp; sort</span>
        <button type="button" className="mobile-sheet-close" onClick={onClose} aria-label="Close filters">
          ×
        </button>
      </div>
      <div className="mobile-sheet-search">
        <input
          type="text"
          value={search}
          onChange={e => setSearch(e.target.value)}
          placeholder="Search all specs…"
          aria-label="Search specs"
          autoComplete="off"
        />
      </div>
      <ul className="mobile-sheet-list">
        {listed.length === 0 && <li className="mobile-sheet-empty">No spec matches “{search}”.</li>}
        {listed.map(attr => {
          const isOpen = expanded === attr.key;
          const filter = filterFor(attr.key);
          const sort = sortFor(attr.key);
          const unit = isOpen && expandedRange ? expandedRange.unit : attr.unit ?? '';
          const selected = new Set(selectedOptions(filter));
          const operator: ComparisonOperator =
            filter?.operator === '<' || filter?.operator === '<=' ? '<' : '>=';
          const q = optionSearch.trim().toLowerCase();
          const shownOptions = q
            ? expandedOptions.filter(o => String(o).toLowerCase().includes(q))
            : expandedOptions;
          return (
            <li key={attr.key} className={`mobile-sheet-row${isOpen ? ' open' : ''}`}>
              <button
                type="button"
                className="mobile-sheet-row-head"
                aria-expanded={isOpen}
                onClick={() => toggleRow(attr)}
              >
                <span className="mobile-sheet-row-label">{attr.displayName}</span>
                <span className={`mobile-sheet-row-summary${hasValue(filter) || sort ? ' active' : ''}`}>
                  {describeFilter(filter, unit)}
                  {sort ? (sort.direction === 'asc' ? ' ↑' : ' ↓') : ''}
                </span>
              </button>
              {isOpen && (
                <div className="mobile-sheet-row-body">
                  {expandedIsRange && expandedRange ? (
                    <>
                      <div className="mobile-sheet-threshold">
                        <div className="mobile-sheet-ops" role="group" aria-label="Comparison">
                          {OPERATORS.map(o => (
                            <button
                              key={o.op}
                              type="button"
                              className={operator === o.op ? 'active' : ''}
                              aria-pressed={operator === o.op}
                              aria-label={o.label}
                              onClick={() => setThreshold(attr, draft, o.op)}
                            >
                              {o.text}
                            </button>
                          ))}
                        </div>
                        <input
                          type="text"
                          inputMode="decimal"
                          value={draft}
                          placeholder="any"
                          aria-label={`${attr.displayName} value`}
                          autoComplete="off"
                          onChange={e => {
                            setDraft(e.target.value);
                            setThreshold(attr, e.target.value, operator);
                          }}
                        />
                        {unit && <span className="mobile-sheet-unit">{unit}</span>}
                      </div>
                      <p className="mobile-sheet-hint">
                        Catalog range {formatNumber(expandedRange.min)} – {formatNumber(expandedRange.max)}
                        {unit ? ` ${unit}` : ''}
                      </p>
                    </>
                  ) : expandedOptions.length === 0 ? (
                    <p className="mobile-sheet-hint">No values to filter on.</p>
                  ) : (
                    <>
                      {expandedOptions.length > OPTION_SEARCH_THRESHOLD && (
                        <input
                          type="text"
                          className="mobile-sheet-option-search"
                          value={optionSearch}
                          onChange={e => setOptionSearch(e.target.value)}
                          placeholder={`Search ${expandedOptions.length} values…`}
                          aria-label={`Search ${attr.displayName} values`}
                          autoComplete="off"
                        />
                      )}
                      <div className="mobile-sheet-options">
                        {shownOptions.map(o => (
                          <button
                            key={String(o)}
                            type="button"
                            className={selected.has(String(o)) ? 'active' : ''}
                            aria-pressed={selected.has(String(o))}
                            onClick={() => toggleOption(attr, o)}
                          >
                            {String(o)}
                          </button>
                        ))}
                      </div>
                    </>
                  )}
                  <div className="mobile-sheet-row-actions">
                    <button
                      type="button"
                      className={sort?.direction === 'asc' ? 'active' : ''}
                      aria-pressed={sort?.direction === 'asc'}
                      onClick={() => setSort(attr, 'asc')}
                    >
                      Sort ↑
                    </button>
                    <button
                      type="button"
                      className={sort?.direction === 'desc' ? 'active' : ''}
                      aria-pressed={sort?.direction === 'desc'}
                      onClick={() => setSort(attr, 'desc')}
                    >
                      Sort ↓
                    </button>
                    {hasValue(filter) && (
                      <button
                        type="button"
                        onClick={() => {
                          setDraft('');
                          replaceFilter(attr, null);
                        }}
                      >
                        Clear
                      </button>
                    )}
                  </div>
                </div>
              )}
            </li>
          );
        })}
      </ul>
      <div className="mobile-sheet-foot">
        <button
          type="button"
          className="mobile-sheet-clear"
          disabled={activeCount === 0}
          onClick={() => {
            setDraft('');
            onFiltersChange(() => []);
            onSortsChange([]);
          }}
        >
          Clear all
        </button>
        <button type="button" className="mobile-sheet-apply" onClick={onClose}>
          Show {matchCount.toLocaleString()} {matchCount === 1 ? 'result' : 'results'}
        </button>
      </div>
    </div>
  );
}
