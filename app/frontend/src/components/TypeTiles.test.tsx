import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import TypeTiles from './TypeTiles';

const cats = [
  { type: 'motor', count: 13010, display_name: 'Motors' },
  { type: 'drive', count: 42, display_name: 'Drives' },
  { type: 'gearhead', count: 0, display_name: 'Gearheads' },
];

describe('<TypeTiles />', () => {
  it('shows a tile per non-empty type with display name and thousands-separated count', () => {
    render(<TypeTiles categories={cats} onPick={() => {}} />);
    expect(screen.getByText('Motors')).toBeInTheDocument();
    expect(screen.getByText('13,010')).toBeInTheDocument();
    expect(screen.getByText('Drives')).toBeInTheDocument();
    expect(screen.getByText('42')).toBeInTheDocument();
  });

  it('gives zero-count types no tile', () => {
    render(<TypeTiles categories={cats} onPick={() => {}} />);
    expect(screen.queryByText('Gearheads')).not.toBeInTheDocument();
  });

  it('renders no tiles for no categories without throwing', () => {
    const { container } = render(<TypeTiles categories={[]} onPick={() => {}} />);
    expect(container.querySelectorAll('button')).toHaveLength(0);
  });

  it('tapping a tile calls onPick with the internal type name', () => {
    const onPick = vi.fn();
    render(<TypeTiles categories={cats} onPick={onPick} />);
    fireEvent.click(screen.getByText('Drives'));
    expect(onPick).toHaveBeenCalledTimes(1);
    expect(onPick).toHaveBeenCalledWith('drive');
  });

  it('tiles are real buttons (keyboard reachable)', () => {
    render(<TypeTiles categories={cats} onPick={() => {}} />);
    expect(screen.getAllByRole('button')).toHaveLength(2);
  });
});
