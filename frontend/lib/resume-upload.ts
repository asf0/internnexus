/** Backend accepts resumes up to 10 MB; keep the UI limit in one place. */
export const MAX_RESUME_BYTES = 10 * 1024 * 1024;
export const RESUME_TOO_LARGE_MESSAGE = 'Resume is too large. Maximum size is 10MB.';
export const RESUME_UPLOAD_FAILED_MESSAGE =
  'Failed to upload resume. Check your connection and try again.';

/** Returns an error message when the file exceeds the upload limit, else null. */
export function resumeSizeError(file: Pick<File, 'size'>): string | null {
  return file.size > MAX_RESUME_BYTES ? RESUME_TOO_LARGE_MESSAGE : null;
}
