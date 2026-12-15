/**
 * Series rollup in the desktop products view (todo/ACTUATOR_OPTIONS.md P1).
 *
 * Contract: for linear_actuator / electric_cylinder, rows sharing
 * (manufacturer, series) render as ONE collapsed `.product-series-row`
 * ("N variants") with a toggle button; variants (`.product-card-minimal`)
 * appear on expand. A series matches only when ONE variant meets every
 * active filter. Other types stay flat. Mobile cards stay flat (not
 * asserted here).
 *
 * Mounted through the real AppProvider with only the network client
 * faked (same convention as ProductList.mobile.test.tsx). Filters are set
 * the way a user sets them: column popover, typed threshold.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AppProvider } from '../context/AppContext';
import { AuthProvider } from '../context/AuthContext';
import { ProjectsProvider } from '../context/ProjectsContext';
import { ConfirmProvider } from './ui/ConfirmDialog';
import ProductList from './ProductList';

const la = (
  id: string,
  manufacturer: string,
  series: string | null,
  push: number,
  payload: number,
  type = 'linear_actuator',
) => ({
  product_id: id,
  product_type: type,
  manufacturer,
  ...(series === null ? {} : { series }),
  part_number: id,
  max_push_force: { value: push, unit: 'N' },
  max_work_load: { value: payload, unit: 'kg' }, // linear_actuator second spec column (Payload)
  continuous_force: { value: payload, unit: 'N' }, // electric_cylinder second spec column
});

// RCP6: hostile split (push>=100 only A; payload>=10 only B).
// ROBO: three variants, two meet both filters.
// EQ: payload identical across variants, push differs.
// SOLO / TOYO rows: singletons (one-row series, missing series).
const actuators = [
  la('RCP6-A', 'IAI', 'RCP6', 150, 5),
  la('RCP6-B', 'IAI', 'RCP6', 50, 20),
  la('ROBO-C', 'IAI', 'ROBO', 200, 30),
  la('ROBO-D', 'IAI', 'ROBO', 300, 40),
  la('ROBO-E', 'IAI', 'ROBO', 120, 5),
  la('EQ-I', 'Tolomatic', 'EQ', 60, 7.5),
  la('EQ-J', 'Tolomatic', 'EQ', 90, 7.5),
  la('SOLO-F', 'IAI', 'Single', 10, 1),
  la('NOSER-G', 'TOYO', null, 11, 2),
  la('NOSER-H', 'TOYO', null, 12, 3),
];

const motors = [
  { product_id: 'M-1', product_type: 'motor', manufacturer: 'Acme', series: 'S1', part_number: 'M-1', rated_power: { value: 100, unit: 'W' } },
  { product_id: 'M-2', product_type: 'motor', manufacturer: 'Acme', series: 'S1', part_number: 'M-2', rated_power: { value: 200, unit: 'W' } },
  { product_id: 'M-3', product_type: 'motor', manufacturer: 'Acme', series: 'S1', part_number: 'M-3', rated_power: { value: 300, unit: 'W' } },
];

const byType = vi.hoisted(() => ({ data: {} as Record<string, unknown[]> }));

vi.mock('../api/client', () => ({
  apiClient: {
    streamProducts: vi.fn(async (t: string, o: { onPage?: (b: unknown[], n: number) => void }) => {
      const r = byType.data[t] ?? [];
      o?.onPage?.(r, r.length);
      return r;
    }),
    listProducts: vi.fn(async (t: string) => byType.data[t] ?? []),
    getSummary: vi.fn(async () => ({})),
    getCategories: vi.fn(async () => [
      { type: 'linear_actuator', count: 10, display_name: 'Linear Actuators' },
      { type: 'electric_cylinder', count: 3, display_name: 'Electric Cylinders' },
      { type: 'motor', count: 3, display_name: 'Motors' },
    ]),
    setAuthToken: vi.fn(),
  },
  default: {},
}));

const originalMatchMedia = window.matchMedia;
function setDesktop() {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: (q: string) => ({
      matches: false,
      media: q,
      addEventListener() {},
      removeEventListener() {},
      addListener() {},
      removeListener() {},
      dispatchEvent: () => true,
    }),
  });
}

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  byType.data = {
    linear_actuator: actuators,
    electric_cylinder: actuators.map((a) => ({ ...a, product_id: `EC-${a.product_id}`, part_number: `EC-${a.part_number}`, product_type: 'electric_cylinder' })),
    motor: motors,
  };
  setDesktop();
});
afterEach(() => {
  Object.defineProperty(window, 'matchMedia', { writable: true, configurable: true, value: originalMatchMedia });
});

async function mountAndPick(tile: string, firstPart: string) {
  const view = render(
    <AuthProvider>
      <AppProvider>
        <ConfirmProvider>
          <MemoryRouter>
            <ProjectsProvider>
              <ProductList />
            </ProjectsProvider>
          </MemoryRouter>
        </ConfirmProvider>
      </AppProvider>
    </AuthProvider>,
  );
  fireEvent.click(await screen.findByText(tile));
  await waitFor(() => {
    expect(view.container.querySelector('.product-grid, .product-card-minimal, .product-series-row')).not.toBeNull();
  });
  // Drop curated default filters, if any, so every fixture row is in play.
  const clear = screen.queryByRole('button', { name: 'Clear' });
  if (clear) fireEvent.click(clear);
  await waitFor(() => {
    expect(view.container.textContent).toContain(firstPart);
  });
  return view;
}

/** Type a >= threshold into a column's popover, then close it. */
async function setThreshold(label: string, value: number) {
  let el: HTMLElement | null = screen.getByText(label, { selector: '*' });
  let trigger: HTMLElement | null = null;
  while (el && !trigger) {
    trigger = within(el).queryByRole('button', { name: 'any' });
    el = el.parentElement;
  }
  expect(trigger, `column "${label}" has an unfiltered trigger`).not.toBeNull();
  fireEvent.click(trigger!);
  const dialog = await screen.findByRole('dialog', { name: `${label} filter` });
  fireEvent.click(within(dialog).getByText('any'));
  const input = await screen.findByLabelText('Override slider with typed value');
  fireEvent.change(input, { target: { value: String(value) } });
  fireEvent.keyDown(input, { key: 'Enter' });
  fireEvent.keyDown(document, { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
}

const seriesRows = (c: HTMLElement) => Array.from(c.querySelectorAll<HTMLElement>('.product-series-row'));
const variantRows = (c: HTMLElement) => Array.from(c.querySelectorAll<HTMLElement>('.product-card-minimal'));
const flatParts = (c: HTMLElement) => variantRows(c).map((r) => r.querySelector('.product-info-part')?.textContent);
const seriesRowFor = (c: HTMLElement, name: string) => {
  const hit = seriesRows(c).find((r) => r.textContent?.includes(name));
  expect(hit, `series row for ${name}`).toBeDefined();
  return hit!;
};
const toggleOf = (row: HTMLElement) => within(row).getByRole('button', { expanded: false });

// Column labels differ per type; both are default-visible columns.
describe.each([
  ['Linear Actuators', 'Thrust', 'Payload'],
  ['Electric Cylinders', 'Max Push Force', 'Continuous Force'],
])('series rollup for %s', (tile, thrust, second) => {
  const pre = tile === 'Electric Cylinders' ? 'EC-' : '';

  it('1. variants sharing (manufacturer, series) collapse into one "N variants" row; variants are not in the DOM', async () => {
    const { container } = await mountAndPick(tile, `${pre}SOLO-F`);
    expect(seriesRows(container)).toHaveLength(3);
    const rcp6 = seriesRowFor(container, 'RCP6');
    expect(rcp6.textContent).toContain('2 variants');
    expect(seriesRowFor(container, 'ROBO').textContent).toContain('3 variants');
    expect(seriesRowFor(container, 'EQ').textContent).toContain('2 variants');
    const parts = flatParts(container);
    for (const hidden of ['RCP6-A', 'RCP6-B', 'ROBO-C', 'ROBO-D', 'ROBO-E', 'EQ-I', 'EQ-J']) {
      expect(parts).not.toContain(`${pre}${hidden}`);
    }
  });

  it('2. the toggle expands/collapses variants; clicking the series row does not open the detail modal', async () => {
    const { container } = await mountAndPick(tile, `${pre}SOLO-F`);
    const row = seriesRowFor(container, 'RCP6');
    const toggle = toggleOf(row);
    expect(toggle.getAttribute('aria-expanded')).toBe('false');

    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(flatParts(container)).toEqual(expect.arrayContaining([`${pre}RCP6-A`, `${pre}RCP6-B`]));
    expect(flatParts(container)).not.toContain(`${pre}ROBO-C`);
    expect(container.ownerDocument.querySelector('.product-detail-overlay')).toBeNull();

    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(flatParts(container)).not.toContain(`${pre}RCP6-A`);

    // Clicking the row body itself must not open the detail modal either.
    fireEvent.click(row);
    expect(container.ownerDocument.querySelector('.product-detail-overlay')).toBeNull();
  });

  it('2b. control: clicking an ordinary row still opens the detail modal', async () => {
    const { container } = await mountAndPick(tile, `${pre}SOLO-F`);
    const solo = variantRows(container).find((r) => r.textContent?.includes(`${pre}SOLO-F`))!;
    fireEvent.click(solo);
    await waitFor(() => expect(container.ownerDocument.querySelector('.product-detail-overlay')).not.toBeNull());
  });

  it('3. singletons (one-row series, missing series) are ordinary rows, never series rows', async () => {
    const { container } = await mountAndPick(tile, `${pre}SOLO-F`);
    expect(flatParts(container).sort()).toEqual([`${pre}NOSER-G`, `${pre}NOSER-H`, `${pre}SOLO-F`].sort());
    for (const s of seriesRows(container)) {
      expect(s.textContent).not.toContain('Single');
      expect(s.textContent).not.toContain('1 variant');
    }
  });

  it('3b. a series reduced to one matching variant by a filter renders as an ordinary row', async () => {
    const { container } = await mountAndPick(tile, `${pre}SOLO-F`);
    await setThreshold(thrust, 100);
    await waitFor(() => expect(flatParts(container)).toContain(`${pre}RCP6-A`));
    expect(flatParts(container)).not.toContain(`${pre}RCP6-B`);
    expect(seriesRows(container).some((s) => s.textContent?.includes('RCP6'))).toBe(false);
    expect(seriesRowFor(container, 'ROBO').textContent).toContain('3 variants');
  });

  it('4. with filters, N counts only variants meeting every filter; a cross-variant split renders no series row', async () => {
    const { container } = await mountAndPick(tile, `${pre}SOLO-F`);
    await setThreshold(thrust, 100);
    await setThreshold(second, 10);
    await waitFor(() => expect(seriesRows(container).some((s) => s.textContent?.includes('RCP6'))).toBe(false));

    // RCP6: A meets thrust only, B meets payload only -> absent entirely.
    expect(container.textContent).not.toContain('RCP6');
    expect(flatParts(container)).not.toContain(`${pre}RCP6-A`);
    expect(flatParts(container)).not.toContain(`${pre}RCP6-B`);

    // ROBO: C and D meet both; E fails payload.
    const robo = seriesRowFor(container, 'ROBO');
    expect(robo.textContent).toContain('2 variants');
    expect(robo.textContent).not.toContain('3 variants');
    fireEvent.click(toggleOf(robo));
    expect(flatParts(container).sort()).toEqual([`${pre}ROBO-C`, `${pre}ROBO-D`].sort());
  });

  it('5. collapsed spec cell shows low-high when variants differ, the single value when equal', async () => {
    const { container } = await mountAndPick(tile, `${pre}SOLO-F`);
    const robo = seriesRowFor(container, 'ROBO');
    expect(robo.textContent).toContain('120-300'); // Thrust across C, D, E
    expect(robo.textContent).toContain('5-40'); // Payload across C, D, E

    const eq = seriesRowFor(container, 'EQ');
    expect(eq.textContent).toContain('60-90'); // Thrust differs
    expect(eq.textContent).toContain('7.5'); // Payload equal in both variants
    expect(eq.textContent).not.toContain('7.5-7.5');
  });

  it('5b. the range narrows to the matching variants when a filter is active', async () => {
    const { container } = await mountAndPick(tile, `${pre}SOLO-F`);
    await setThreshold(thrust, 150);
    // ROBO matches C (200) and D (300) only.
    await waitFor(() => expect(seriesRowFor(container, 'ROBO').textContent).toContain('2 variants'));
    const robo = seriesRowFor(container, 'ROBO');
    expect(robo.textContent).toContain('200-300');
    expect(robo.textContent).not.toContain('120');
  });
});

describe('other product types are unaffected', () => {
  it('6. motors sharing manufacturer and series render as flat rows with no series rows', async () => {
    const { container } = await mountAndPick('Motors', 'M-1');
    expect(seriesRows(container)).toHaveLength(0);
    expect(flatParts(container).sort()).toEqual(['M-1', 'M-2', 'M-3']);
    expect(container.textContent).not.toMatch(/\d+ variants/);
  });
});
