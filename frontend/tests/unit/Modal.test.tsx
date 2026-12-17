import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import Modal from '@/components/modals/Modal';

afterEach(() => {
  cleanup();
});

describe('Modal', () => {
  it('renders into <body>, outside an ancestor that would contain a fixed overlay', () => {
    const { container } = render(
      <div style={{ backdropFilter: 'blur(4px)' }}>
        <Modal isOpen onClose={vi.fn()} title="Sign in">
          content
        </Modal>
      </div>
    );

    const dialog = screen.getByRole('dialog', { name: 'Sign in' });
    expect(container).not.toContainElement(dialog);
    expect(document.body).toContainElement(dialog);
  });

  it('renders nothing while closed', () => {
    render(
      <Modal isOpen={false} onClose={vi.fn()} title="Sign in">
        content
      </Modal>
    );

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('Modal focus', () => {
  it('moves focus into the dialog and returns it to the trigger on close', () => {
    const trigger = document.createElement('button');
    document.body.append(trigger);
    trigger.focus();

    const { rerender } = render(
      <Modal isOpen onClose={vi.fn()} title="Sign in">
        <button type="button">Continue</button>
      </Modal>
    );
    expect(screen.getByRole('dialog', { name: 'Sign in' })).toHaveFocus();

    rerender(
      <Modal isOpen={false} onClose={vi.fn()} title="Sign in">
        <button type="button">Continue</button>
      </Modal>
    );
    expect(trigger).toHaveFocus();
    trigger.remove();
  });

  it('leaves focus on a child that focused itself', () => {
    render(
      <Modal isOpen onClose={vi.fn()} title="Rename">
        {/* eslint-disable-next-line jsx-a11y/no-autofocus */}
        <input aria-label="Name" autoFocus />
      </Modal>
    );

    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveFocus();
  });

  it('wraps Tab from the last control back into the overlay', async () => {
    const user = userEvent.setup();
    render(
      <>
        <button type="button">Page behind</button>
        <Modal isOpen onClose={vi.fn()} title="Sign in">
          <button type="button">Continue</button>
        </Modal>
      </>
    );

    screen.getByRole('button', { name: 'Continue' }).focus();
    await user.tab();
    expect(screen.getByRole('button', { name: 'Page behind' })).not.toHaveFocus();
    expect(screen.getByRole('button', { name: 'Close modal' })).toHaveFocus();
  });
});
