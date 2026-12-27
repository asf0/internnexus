import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { JobDetailPanelContainer } from '@/components/jobs/JobDetailPanelContainer';
import type { JobSummary } from '@/lib/types/job';

const job = (id: string) => ({ id, title: id, company: 'c', location: 'l' }) as JobSummary;

function panel(selected: JobSummary | null, onClose: () => void = () => {}) {
  return (
    <>
      <button data-testid="card">card</button>
      <JobDetailPanelContainer
        job={selected}
        detail={null}
        error={null}
        isUnavailable={false}
        onRetry={() => {}}
        onClose={onClose}
      />
    </>
  );
}

const width = window.innerWidth;
const setWidth = (value: number) =>
  Object.defineProperty(window, 'innerWidth', { configurable: true, value });

describe('JobDetailPanelContainer focus', () => {
  const focus = vi.spyOn(HTMLElement.prototype, 'focus');
  const flush = () => act(() => void vi.runAllTimers());

  beforeEach(() => {
    vi.useFakeTimers();
    focus.mockClear();
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    setWidth(width);
  });

  it('moves focus into the mobile dialog on open and back to the card on close', () => {
    setWidth(390);
    const view = render(panel(null));
    const card = view.getByTestId('card');
    card.focus();

    view.rerender(panel(job('a')));
    flush();
    expect(view.getByRole('dialog')).toContainElement(document.activeElement as HTMLElement);
    expect(document.body.style.overflow).toBe('hidden');

    view.rerender(panel(null));
    expect(card).toHaveFocus();
    expect(document.body.style.overflow).toBe('');
    // Every programmatic focus after the card's own must leave the scroll alone.
    expect(focus.mock.calls.slice(1).every(([o]) => o?.preventScroll === true)).toBe(true);
  });

  it('does not touch focus when the job or the close handler changes', () => {
    setWidth(390);
    const view = render(panel(job('a')));
    flush();
    focus.mockClear();

    view.rerender(panel(job('b')));
    view.rerender(panel(job('b'), () => {}));
    flush();

    expect(focus).not.toHaveBeenCalled();
  });

  it('never moves focus next to the desktop panel', () => {
    setWidth(1440);
    const view = render(panel(null));
    view.rerender(panel(job('a')));
    flush();
    view.rerender(panel(job('b')));
    flush();
    view.rerender(panel(null));

    expect(focus).not.toHaveBeenCalled();
  });

  it('returns focus to the last opened card when closing the desktop panel would lose it', () => {
    setWidth(1440);
    const view = render(panel(null));
    const card = view.getByTestId('card');
    card.focus();
    view.rerender(panel(job('a')));
    flush();
    const close = view.getAllByRole('button', { name: 'Close job details' }).at(-1)!;
    close.focus();
    // Switching jobs from inside the panel must not forget the card.
    view.rerender(panel(job('b')));
    flush();
    focus.mockClear();

    view.rerender(panel(null));

    expect(card).toHaveFocus();
    expect(focus).toHaveBeenCalledExactlyOnceWith({ preventScroll: true });
  });

  it('leaves focus alone when the desktop panel closes while the visitor is elsewhere', () => {
    setWidth(1440);
    const view = render(panel(null));
    view.getByTestId('card').focus();
    view.rerender(panel(job('a')));
    flush();
    const search = document.body.appendChild(document.createElement('input'));
    search.focus();
    view.rerender(panel(null));
    expect(search).toHaveFocus();
    search.remove();
  });

  it('closes on Escape with the latest handler', () => {
    const first = vi.fn();
    const latest = vi.fn();
    const view = render(panel(job('a'), first));
    view.rerender(panel(job('a'), latest));

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));

    expect(first).not.toHaveBeenCalled();
    expect(latest).toHaveBeenCalledOnce();
  });

  it('releases the mobile body scroll lock when resized to desktop width and mounts only one panel', () => {
    setWidth(390);
    const view = render(panel(job('a')));
    flush();

    expect(document.body.style.overflow).toBe('hidden');
    expect(view.getAllByRole('button', { name: 'Close job details' })).toHaveLength(1);
    const dialog = view.getByRole('dialog');
    const titleId = dialog.getAttribute('aria-labelledby');
    expect(titleId).toBeTruthy();
    expect(document.querySelectorAll(`[id="${titleId}"]`)).toHaveLength(1);

    act(() => {
      setWidth(1440);
      window.dispatchEvent(new Event('resize'));
    });

    expect(document.body.style.overflow).toBe('');
    expect(view.queryByRole('dialog')).not.toBeInTheDocument();
    expect(view.getAllByRole('button', { name: 'Close job details' })).toHaveLength(1);
  });
});
