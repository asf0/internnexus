import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import ProfileExtras from '@/components/profile/ProfileExtras';
import { uploadUserResume } from '@/app/actions/user';

const offline = vi.hoisted(() => () => vi.fn().mockRejectedValue(new Error('network down')));
vi.mock('@/app/actions/user', () => ({
  deleteUserResume: offline(),
  markAllNotificationsRead: offline(),
  markNotificationRead: offline(),
  deleteNotification: offline(),
  clearAllNotifications: offline(),
  uploadUserResume: vi.fn(),
}));

afterEach(() => {
  cleanup();
});

describe('ProfileExtras', () => {
  it('presents resume status without exposing internal hashes or model details', () => {
    render(
      <ProfileExtras
        initialResume={{
          id: 'resume-1',
          file_name: 'resume.pdf',
          file_hash: 'secret-internal-hash',
          content_hash: null,
          status: 'ready',
          has_embedding: true,
          embedding_model: 'internal-model',
          embedding_dim: 1024,
          last_embedded_at: '2026-07-02T00:00:00Z',
          embedding_error: null,
          uploaded_at: '2026-07-01T00:00:00Z',
          updated_at: '2026-07-02T00:00:00Z',
        }}
        initialNotifications={[]}
        initialSavedJobs={[]}
      />
    );

    expect(screen.getByText('Ready for matching')).toBeInTheDocument();
    expect(screen.queryByText(/secret-internal-hash/)).not.toBeInTheDocument();
    expect(screen.queryByText(/internal-model/)).not.toBeInTheDocument();
  });

  it('formats notification types and links to the saved-jobs search', () => {
    render(
      <ProfileExtras
        initialResume={null}
        initialNotifications={[
          {
            id: 'notification-1',
            type: 'resume.updated',
            payload: { message: 'Resume is ready' },
            is_read: false,
            created_at: '2026-07-02T00:00:00Z',
            read_at: null,
          },
        ]}
        initialSavedJobs={[
          {
            id: 'saved-1',
            job_id: 'job-1',
            created_at: '2026-07-02T00:00:00Z',
            job: {
              id: 'job-1',
              source: 'greenhouse',
              title: 'Software Engineer',
              company: 'Example',
              location: 'Remote',
              city: null,
              state: null,
              country: null,
              apply_url: 'https://example.com/apply',
              job_category: null,
              job_type: null,
              work_mode: 'remote',
              posted_at: '2026-07-01T00:00:00Z',
              is_active: true,
            },
          },
        ]}
      />
    );

    expect(screen.getByText('Resume Updated')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View all saved jobs' })).toHaveAttribute(
      'href',
      '/?saved_only=1'
    );
  });

  it.each([
    ['Remove Resume', /failed to delete resume/i],
    ['Mark all as read', /failed to mark all notifications/i],
    ['Mark as read', /failed to mark notification/i],
    ['Delete', /failed to delete notification/i],
    ['Clear all', /failed to clear notifications/i],
  ])('reports a network failure of "%s"', async (name, expected) => {
    render(
      <ProfileExtras
        initialResume={{ id: 'r', file_name: 'cv.pdf', status: 'ready' } as never}
        initialNotifications={[
          { id: 'n', type: 'x', payload: {}, is_read: false, created_at: '', read_at: null },
        ]}
        initialSavedJobs={[]}
      />
    );

    fireEvent.click(screen.getByRole('button', { name }));
    // "Clear all" asks first; its confirmation button has the same name.
    if (name === 'Clear all') fireEvent.click(screen.getAllByRole('button', { name })[1]);

    expect(await screen.findByText(expected)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove Resume' })).toBeEnabled();
  });

  it('renders error alert styling for server errors without "failed"/"error" and clears Selected filename', async () => {
    vi.mocked(uploadUserResume).mockResolvedValueOnce({
      success: false,
      error: 'Only PDF and TXT files are accepted',
    });

    render(<ProfileExtras initialResume={null} initialNotifications={[]} initialSavedJobs={[]} />);

    const fileInput = screen.getByLabelText(/Upload Resume/i);
    const file = new File(['hello'], 'bad.docx', { type: 'application/octet-stream' });
    fireEvent.change(fileInput, { target: { files: [file] } });

    const alertText = await screen.findByText('Only PDF and TXT files are accepted');
    expect(alertText.closest('div.border')?.className).toContain('bg-red-50');
    expect(screen.queryByText(/Selected: bad\.docx/)).not.toBeInTheDocument();
  });

  it('renders info alert styling while a resume upload is in progress', () => {
    vi.mocked(uploadUserResume).mockReturnValueOnce(new Promise(() => {}));

    render(<ProfileExtras initialResume={null} initialNotifications={[]} initialSavedJobs={[]} />);

    const fileInput = screen.getByLabelText(/Upload Resume/i);
    const file = new File(['hello'], 'cv.pdf', { type: 'application/pdf' });
    fireEvent.change(fileInput, { target: { files: [file] } });

    const progress = screen.getByText('Uploading resume and generating embedding...');
    expect(progress.closest('div.border')?.className).toContain('bg-blue-50');
  });
});
