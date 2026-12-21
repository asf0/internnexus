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

  it('closes on Escape with the latest handler', () => {
    const first = vi.fn();
    const latest = vi.fn();
    const view = render(panel(job('a'), first));
    view.rerender(panel(job('a'), latest));

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));

    expect(first).not.toHaveBeenCalled();
    expect(latest).toHaveBeenCalledOnce();
  });
});
