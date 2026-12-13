import { beforeEach, describe, expect, it } from 'vitest';
import { PENDING_APPLY_MAX_AGE_MS, readPendingApply, storePendingApply } from '@/lib/pending-apply';

describe('pending apply storage', () => {
  beforeEach(() => sessionStorage.clear());

  it('returns a fresh entry', () => {
    storePendingApply('https://example.com/apply', 'job-1', 1000);
    expect(readPendingApply(1000 + 5000)).toEqual({
      url: 'https://example.com/apply',
      jobId: 'job-1',
    });
  });

  it('drops and clears entries older than the max age', () => {
    storePendingApply('https://example.com/apply', 'job-1', 1000);
    expect(readPendingApply(1000 + PENDING_APPLY_MAX_AGE_MS + 1)).toBeNull();
    expect(sessionStorage.getItem('pendingApplyUrl')).toBeNull();
    expect(sessionStorage.getItem('pendingApplyJobId')).toBeNull();
  });

  it('treats entries without a timestamp as stale', () => {
    sessionStorage.setItem('pendingApplyUrl', 'https://example.com/apply');
    expect(readPendingApply()).toBeNull();
    expect(sessionStorage.getItem('pendingApplyUrl')).toBeNull();
  });
});
