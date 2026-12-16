/**
 * Phone-width product list, end to end through the real AppProvider with
 * only the network client faked (convention: see src/test/smokeRender).
 *
 * Contract: start screen shows the prompt + a tile per non-empty type;
 * picking a tile loads that type; <=700px renders cards + a "Filter & sort"
 * button instead of the spec table; desktop renders the table.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AppProvider } from '../context/AppContext';
import { AuthProvider } from '../context/AuthContext';
import { ConfirmProvider } from './ui/ConfirmDialog';
import ProductList from './ProductList';
import { apiClient } from '../api/client';

const rows = [
  { product_id: 'm1', product_type: 'motor', part_number: 'MP-1', manufacturer: 'Acme', rated_power: { value: 100, unit: 'W' } },
  { product_id: 'm2', product_type: 'motor', part_number: 'MP-2', manufacturer: 'Globex', rated_power: { value: 900, unit: 'W' } },
  { product_id: 'm3', product_type: 'motor', manufacturer: 'Initech', rated_power: { value: 500, unit: 'W' } },
];

vi.mock('../api/client', () => ({
  apiClient: {
    streamProducts: vi.fn(async (_t: unknown, o: { onPage?: (b: unknown[], n: number) => void }) => {
      o?.onPage?.(rows, rows.length);
      return rows;
    }),
    listProducts: vi.fn(async () => rows),
    getSummary: vi.fn(async () => ({})),
    getCategories: vi.fn(async () => [
      { type: 'motor', count: 13010, display_name: 'Motors' },
      { type: 'gearhead', count: 0, display_name: 'Gearheads' },
    ]),
    setAuthToken: vi.fn(),
  },
  default: {},
}));

const originalMatchMedia = window.matchMedia;

function setWidth(narrow: boolean) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: (q: string) => ({
      matches: narrow,
      media: q,
      addEventListener() {},
      removeEventListener() {},
      addListener() {},
      removeListener() {},
      dispatchEvent: () => true,
    }),
  });
}

function mount() {
  return render(
    <AuthProvider>
      <AppProvider>
        <ConfirmProvider>
          <MemoryRouter>
            <ProductList />
          </MemoryRouter>
        </ConfirmProvider>
      </AppProvider>
    </AuthProvider>,
  );
}

/** Pick Motors and drop the curated default filters so every fixture row shows. */
async function pickMotorsAndClear(container: HTMLElement) {
  fireEvent.click(await screen.findByText('Motors'));
  const clear = await screen.findByRole('button', { name: 'Clear' });
  fireEvent.click(clear);
  await waitFor(() => {
    expect(container.querySelectorAll('.mobile-card, .product-grid').length).toBeGreaterThan(0);
  });
}

beforeEach(() => {
  vi.clearAllMocks();
});
afterEach(() => {
  Object.defineProperty(window, 'matchMedia', { writable: true, configurable: true, value: originalMatchMedia });
});

describe('start screen (any width)', () => {
  for (const narrow of [true, false]) {
    it(`shows the prompt and only non-empty tiles (narrow=${narrow})`, async () => {
      setWidth(narrow);
      mount();
      expect(await screen.findByText('Select a product type to begin')).toBeInTheDocument();
      expect(await screen.findByText('13,010')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Motors/ })).toBeInTheDocument();
      // zero-count type: no tile (it stays in the dropdown)
      expect(screen.queryByRole('button', { name: /Gearheads/ })).not.toBeInTheDocument();
    });
  }

  it('tapping a tile loads products for that type', async () => {
    setWidth(false);
    mount();
    fireEvent.click(await screen.findByText('Motors'));
    await waitFor(() => {
      expect(apiClient.streamProducts).toHaveBeenCalled();
    });
    expect((apiClient.streamProducts as ReturnType<typeof vi.fn>).mock.calls[0][0]).toBe('motor');
    await waitFor(() => {
      expect(screen.queryByText('Select a product type to begin')).not.toBeInTheDocument();
    });
  });
});

describe('phone width (<=700px)', () => {
  it('renders one card per product, no spec table', async () => {
    setWidth(true);
    const { container } = mount();
    await pickMotorsAndClear(container);
    expect(container.querySelectorAll('.mobile-card')).toHaveLength(3);
    expect(container.querySelector('.product-grid')).toBeNull();
    expect(screen.getByText('MP-1')).toBeInTheDocument();
    expect(screen.getByText('Acme')).toBeInTheDocument();
    // the record without a part number shows N/A
    expect(screen.getByText('N/A')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Filter & sort/ })).toBeInTheDocument();
  });

  it('"Filter & sort" opens the labelled dialog; a filter shows " (n)" on the button; Show N results closes it', async () => {
    setWidth(true);
    const { container } = mount();
    await pickMotorsAndClear(container);

    expect(screen.queryByRole('dialog', { name: 'Filters and sort' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Filter & sort/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Filters and sort' });
    expect(dialog).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Search specs'), { target: { value: 'rated power' } });
    fireEvent.click(within(dialog).getByText('Rated Power'));
    fireEvent.change(screen.getByLabelText('Rated Power value'), { target: { value: '400' } });

    // 100 W row filtered out; 2 results remain
    const apply = await screen.findByRole('button', { name: 'Show 2 results' });
    fireEvent.click(apply);
    expect(screen.queryByRole('dialog', { name: 'Filters and sort' })).not.toBeInTheDocument();
    await waitFor(() => {
      expect(container.querySelectorAll('.mobile-card')).toHaveLength(2);
    });
    expect(screen.getByRole('button', { name: 'Filter & sort (1)' })).toBeInTheDocument();
  });
});

describe('desktop width (>700px)', () => {
  it('renders the table; no cards and no "Filter & sort" button', async () => {
    setWidth(false);
    const { container } = mount();
    await pickMotorsAndClear(container);
    expect(container.querySelector('.product-grid')).not.toBeNull();
    expect(container.querySelectorAll('.mobile-card')).toHaveLength(0);
    expect(screen.queryByRole('button', { name: /Filter & sort/ })).not.toBeInTheDocument();
  });
});
