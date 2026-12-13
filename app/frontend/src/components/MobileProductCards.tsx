/**
 * Phone-width replacement for the spec table rows: one card per product
 * with the part number, manufacturer and the leading visible specs.
 * Tapping a card opens the same detail modal a table row does.
 */
import type { Product } from '../types/models';
import type { AttributeMetadata } from '../types/filters';
import type { UnitSystem } from '../utils/unitConversion';
import { formatValue } from '../utils/formatting';
import './MobileProductCards.css';

/** Specs shown per card. More than this and a card stops being scannable. */
export const CARD_SPEC_LIMIT = 4;

const isEmpty = (v: unknown): boolean =>
  v === null || v === undefined || v === '' || (Array.isArray(v) && v.length === 0);

/**
 * Order the candidate specs for cards: specs the user is filtering or
 * sorting on first (those are what they are comparing — taken from every
 * spec of the type, since the filter sheet can reach specs that are not
 * visible table columns), then the table's visible column order.
 * Manufacturer is rendered in the card header.
 */
export function orderCardSpecs(
  visible: readonly AttributeMetadata[],
  priorityKeys: readonly string[],
  all: readonly AttributeMetadata[] = visible,
): { ordered: AttributeMetadata[]; priorityCount: number } {
  const priority = new Set(priorityKeys.filter(k => k !== 'manufacturer'));
  const first = all.filter(c => priority.has(c.key));
  const rest = visible.filter(c => c.key !== 'manufacturer' && !priority.has(c.key));
  return { ordered: [...first, ...rest], priorityCount: first.length };
}

/**
 * Specs one card shows. Priority specs always appear (an empty value there
 * is information: this product has no figure for what you filtered on);
 * the remaining slots go to the first specs this product actually has, so
 * a sparse record doesn't render a card full of dashes.
 */
export function specsForProduct(
  record: Record<string, unknown>,
  ordered: readonly AttributeMetadata[],
  priorityCount: number,
  limit: number = CARD_SPEC_LIMIT,
): AttributeMetadata[] {
  const cap = Math.max(0, limit);
  const out = ordered.slice(0, Math.min(priorityCount, cap));
  for (let i = priorityCount; i < ordered.length && out.length < cap; i++) {
    if (!isEmpty(record[ordered[i].key])) out.push(ordered[i]);
  }
  return out;
}

interface MobileProductCardsProps {
  products: readonly Product[];
  /** Candidate specs, priority ones first (see orderCardSpecs). */
  specs: readonly AttributeMetadata[];
  priorityCount: number;
  unitSystemFor: (key: string) => UnitSystem;
  onOpen: (product: Product, event: React.MouseEvent) => void;
}

export default function MobileProductCards({ products, specs, priorityCount, unitSystemFor, onOpen }: MobileProductCardsProps) {
  return (
    <ul className="mobile-cards">
      {products.map(product => {
        const record = product as unknown as Record<string, unknown>;
        const manufacturer = typeof record.manufacturer === 'string' ? record.manufacturer : '';
        return (
          <li key={product.product_id}>
            <button type="button" className="mobile-card" onClick={(e) => onOpen(product, e)}>
              <span className="mobile-card-head">
                <span className="mobile-card-part">{product.part_number || 'N/A'}</span>
                {manufacturer && <span className="mobile-card-mfr">{manufacturer}</span>}
              </span>
              <span className="mobile-card-specs">
                {specsForProduct(record, specs, priorityCount).map(spec => {
                  const value = record[spec.key];
                  return (
                    <span className="mobile-card-spec" key={spec.key}>
                      <span className="mobile-card-spec-label">{spec.displayName}</span>
                      <span className="mobile-card-spec-value">
                        {isEmpty(value) ? '—' : formatValue(value, 0, 5, unitSystemFor(spec.key))}
                      </span>
                    </span>
                  );
                })}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
