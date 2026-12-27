import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import MultiSelect from '@/components/common/MultiSelect';

afterEach(() => {
  cleanup();
});

const options = ['remote', 'hybrid', 'onsite'];
const labelMap = { remote: 'Remote', hybrid: 'Hybrid', onsite: 'On-site' };

describe('MultiSelect', () => {
  it('renders the trigger button with menu semantics', () => {
    render(
      <MultiSelect
        options={options}
        selected={[]}
        onChange={vi.fn()}
        placeholder="Select locations"
        labelMap={labelMap}
      />
    );

    const trigger = screen.getByRole('button', { name: /select locations/i });
    expect(trigger).toHaveAttribute('aria-haspopup', 'menu');
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
  });

  it('opens the menu and exposes checked options', async () => {
    const user = userEvent.setup();
    const handleChange = vi.fn();
    render(
      <MultiSelect
        options={options}
        selected={['remote']}
        onChange={handleChange}
        placeholder="Select locations"
        labelMap={labelMap}
      />
    );

    await user.click(screen.getByRole('button', { name: /select locations/i }));

    expect(screen.getByRole('menu')).toBeInTheDocument();

    const optionElements = screen.getAllByRole('menuitemcheckbox');
    expect(optionElements).toHaveLength(3);
    expect(optionElements[0]).toHaveAttribute('aria-checked', 'true');
    expect(optionElements[1]).toHaveAttribute('aria-checked', 'false');
  });

  it('toggles options with click', async () => {
    const user = userEvent.setup();
    const handleChange = vi.fn();
    render(
      <MultiSelect
        options={options}
        selected={[]}
        onChange={handleChange}
        placeholder="Select locations"
        labelMap={labelMap}
      />
    );

    await user.click(screen.getByRole('button', { name: /select locations/i }));
    await user.click(screen.getByRole('menuitemcheckbox', { name: 'Hybrid' }));

    expect(handleChange).toHaveBeenCalledWith(['hybrid']);
  });

  it('focuses search when opened and closes with Escape', async () => {
    const user = userEvent.setup();
    render(
      <MultiSelect
        options={options}
        selected={[]}
        onChange={vi.fn()}
        placeholder="Select locations"
        labelMap={labelMap}
      />
    );

    const trigger = screen.getByRole('button', { name: /select locations/i });
    await user.click(trigger);
    expect(screen.getByRole('menu')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Search...')).toHaveFocus();

    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
  });

  describe('with thousands of options', () => {
    const many = Array.from({ length: 5000 }, (_, i) => `Company ${String(i).padStart(4, '0')}`);
    const rows = () => screen.getAllByRole('menuitemcheckbox');

    async function open(selected: string[], onChange = vi.fn()) {
      const user = userEvent.setup();
      const props = { options: many, onChange, placeholder: 'Company' };
      const view = render(<MultiSelect {...props} selected={selected} />);
      await user.click(screen.getByRole('button', { name: 'Company' }));
      const select = (next: string[]) => view.rerender(<MultiSelect {...props} selected={next} />);
      return { user, onChange, select };
    }

    it('renders 100 rows, says so, and finds the rest by typing', async () => {
      const { user } = await open([]);

      expect(rows()).toHaveLength(100);
      const search = screen.getByPlaceholderText('Search...');
      expect(screen.getByRole('status')).toHaveTextContent(/keep typing/i);
      expect(search).toHaveAccessibleDescription(/keep typing/i);

      await user.type(search, 'company 4321');
      expect(rows().map((row) => row.textContent)).toEqual(['Company 4321']);
      expect(screen.queryByText(/keep typing/i)).not.toBeInTheDocument();
    });

    it('keeps selected values visible and removable outside the first 100', async () => {
      const { user, onChange } = await open(['Company 4999']);

      expect(rows()).toHaveLength(100);
      expect(rows()[0]).toHaveTextContent('Company 4999');
      expect(rows()[0]).toHaveAttribute('aria-checked', 'true');

      await user.click(rows()[0]);
      expect(onChange).toHaveBeenCalledWith([]);
    });

    it('shows every selected value even past 100 of them', async () => {
      await open(many.slice(-120));

      expect(rows().filter((row) => row.getAttribute('aria-checked') === 'true')).toHaveLength(120);
    });

    it('does not lose keyboard focus when a deselected row drops out of the list', async () => {
      const { user, select } = await open(['Company 4999']);

      rows()[0].focus();
      await user.keyboard('{Enter}');
      select([]);

      expect(screen.queryByRole('menuitemcheckbox', { name: 'Company 4999' })).toBeNull();
      expect(screen.getByPlaceholderText('Search...')).toHaveFocus();
    });

    // Focusing the search field would open the on-screen keyboard on a tap.
    it('leaves the focus alone when the row was deselected by pointer', async () => {
      const { user, select } = await open(['Company 4999']);

      await user.click(rows()[0]);
      select([]);

      expect(screen.getByPlaceholderText('Search...')).not.toHaveFocus();
    });
  });

  it('shows no hint when every option fits', async () => {
    const user = userEvent.setup();
    render(<MultiSelect options={options} selected={[]} onChange={vi.fn()} placeholder="Mode" />);
    await user.click(screen.getByRole('button', { name: 'Mode' }));
    expect(screen.queryByText(/keep typing/i)).not.toBeInTheDocument();
  });
});
