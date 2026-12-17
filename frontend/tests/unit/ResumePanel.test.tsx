import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ResumePanel, resumeCallbackUrl } from '@/components/toolbar/ResumePanel';

const authModal = vi.hoisted(() => vi.fn());
const query = vi.hoisted(() => ({ current: '' }));
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(query.current),
}));
vi.mock('next/dynamic', () => ({
  default: () => (props: { callbackUrl?: string }) => {
    authModal(props);
    return <div role="dialog">auth modal</div>;
  },
}));

const noop = () => {};
const baseProps = {
  isOpen: true,
  isMatching: false,
  isMatched: false,
  matchResult: null,
  onProfileResumeMatch: noop,
  onResumeFormSubmit: noop,
  onClearMatches: noop,
};

afterEach(() => {
  cleanup();
  authModal.mockReset();
  query.current = '';
});

describe('ResumePanel', () => {
  it('explains resume matching to signed-out visitors and returns them to the panel', async () => {
    query.current = 'search=react&job_type=internship';
    const user = userEvent.setup();
    render(<ResumePanel {...baseProps} isAuthenticated={false} />);

    expect(screen.queryByLabelText(/Upload resume/)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Sign in to match' }));

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(authModal).toHaveBeenCalledWith(
      expect.objectContaining({
        callbackUrl: '/?search=react&job_type=internship&open_resume=1',
      })
    );
  });

  it('shows the upload form to signed-in users', () => {
    render(<ResumePanel {...baseProps} isAuthenticated />);

    expect(screen.getByLabelText(/Upload resume/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Sign in to match' })).not.toBeInTheDocument();
  });

  it('renders nothing while closed', () => {
    const { container } = render(
      <ResumePanel {...baseProps} isOpen={false} isAuthenticated={false} />
    );

    expect(container).toBeEmptyDOMElement();
  });
});

describe('resumeCallbackUrl', () => {
  it('keeps filters but drops paging and sign-in params', () => {
    expect(resumeCallbackUrl('remote=1&page=3&auth=required&callbackUrl=%2Fprofile')).toBe(
      '/?remote=1&open_resume=1'
    );
    expect(resumeCallbackUrl('')).toBe('/?open_resume=1');
  });
});
