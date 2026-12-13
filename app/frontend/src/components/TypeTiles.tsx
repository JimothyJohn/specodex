/**
 * Start screen: one tile per product type with its record count. Tapping a
 * tile is the same action as choosing the type in the toolbar dropdown.
 */
import type { ProductCategory } from '../context/AppContext';
import './TypeTiles.css';

interface TypeTilesProps {
  categories: ProductCategory[];
  onPick: (type: string) => void;
}

export default function TypeTiles({ categories, onPick }: TypeTilesProps) {
  // Types with no records stay reachable from the dropdown but don't get a
  // tile: a "0" tile is a dead end on the first screen.
  const stocked = categories.filter(c => c.count > 0);
  if (stocked.length === 0) return null;
  return (
    <ul className="type-tiles" aria-label="Product types">
      {stocked.map(c => (
        <li key={c.type}>
          <button type="button" className="type-tile" onClick={() => onPick(c.type)}>
            <span className="type-tile-name">{c.display_name}</span>
            <span className="type-tile-count">{c.count.toLocaleString()}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}
