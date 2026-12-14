import { beforeEach, describe, expect, it } from 'vitest';
import {
  SIGNIN_PROMPT_SNOOZE_MS,
  dismissSignInPrompt,
  shouldShowSignInPrompt,
} from '@/lib/signin-prompt';

describe('signin prompt snooze', () => {
  beforeEach(() => localStorage.clear());

  it('shows by default, hides within the window, shows again after it', () => {
    expect(shouldShowSignInPrompt(1000)).toBe(true);
    dismissSignInPrompt(1000);
    expect(shouldShowSignInPrompt(1000 + SIGNIN_PROMPT_SNOOZE_MS - 1)).toBe(false);
    expect(shouldShowSignInPrompt(1000 + SIGNIN_PROMPT_SNOOZE_MS + 1)).toBe(true);
  });

  it('ignores a corrupt stored value', () => {
    localStorage.setItem('signinPromptDismissedAt', 'nope');
    expect(shouldShowSignInPrompt()).toBe(true);
  });
});
