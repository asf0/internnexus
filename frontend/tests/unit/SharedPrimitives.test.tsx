import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  FormField,
  IconButton,
  LoadingSpinner,
  PageHeader,
  Select,
  Textarea,
} from '@/components/ui';

afterEach(cleanup);

describe('shared UI primitives', () => {
  it('composes a card with semantic headings and descriptions', () => {
    render(
      <Card>
        <CardHeader>
          <div>
            <CardTitle>Profile</CardTitle>
            <CardDescription>Manage your information</CardDescription>
          </div>
        </CardHeader>
        <CardContent>Content</CardContent>
      </Card>
    );

    expect(screen.getByRole('heading', { name: 'Profile', level: 2 })).toBeInTheDocument();
    expect(screen.getByText('Manage your information')).toBeInTheDocument();
  });

  it('renders page actions and accessible form controls', async () => {
    const user = userEvent.setup();
    const onAction = vi.fn();
    render(
      <>
        <PageHeader
          title="Settings"
          description="Account preferences"
          actions={
            <IconButton label="Save settings" onClick={onAction}>
              S
            </IconButton>
          }
        />
        <label htmlFor="notes">Notes</label>
        <Textarea id="notes" />
        <label htmlFor="duration">Duration</label>
        <Select id="duration" defaultValue="90">
          <option value="90">90 days</option>
        </Select>
      </>
    );

    await user.click(screen.getByRole('button', { name: 'Save settings' }));
    expect(onAction).toHaveBeenCalledOnce();
    expect(screen.getByRole('heading', { name: 'Settings', level: 1 })).toBeInTheDocument();
    expect(screen.getByLabelText('Notes')).toBeInTheDocument();
    expect(screen.getByLabelText('Duration')).toHaveValue('90');
  });

  it('applies error border styling on FormField input when error is set', () => {
    render(<FormField label="Email" value="" onChange={() => {}} error="Email is required" />);

    const input = screen.getByLabelText('Email');
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input.className).toContain('border-danger');
    expect(screen.getByText('Email is required')).toBeInTheDocument();
  });

  it('keeps Textarea aria-invalid=true when error is set even if props include aria-invalid=false', () => {
    render(<Textarea aria-label="Bio" error="Too long" aria-invalid={false} />);

    const textarea = screen.getByLabelText('Bio');
    expect(textarea).toHaveAttribute('aria-invalid', 'true');
    expect(textarea.className).toContain('border-danger');
  });

  it('renders LoadingSpinner output as inline-block so dimensions do not collapse in block layouts', () => {
    render(<LoadingSpinner />);

    const spinner = screen.getByRole('status', { name: 'Loading' });
    expect(spinner.className).toContain('inline-block');
  });
});
