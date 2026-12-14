const DATE_OPTIONS: Intl.DateTimeFormatOptions = {
  year: 'numeric',
  month: 'short',
  day: 'numeric',
  // Fixed zone: server (UTC) and browser must render the same text or React
  // reports a hydration mismatch.
  timeZone: 'UTC',
};

export function formatDisplayDate(value: string | number | Date): string {
  return new Date(value).toLocaleDateString('en-US', DATE_OPTIONS);
}
