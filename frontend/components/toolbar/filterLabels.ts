/**
 * URL-keyed filter labels (hyphenated: `full-time`, `on-site`), distinct from
 * the backend's underscore-keyed stored enum maps in `lib/constants.ts`.
 */
export const jobTypes = ['internship', 'full-time', 'part-time'];
export const workModes = ['remote', 'hybrid', 'on-site'];

export const jobTypeLabelMap: Record<string, string> = {
  internship: 'Internship',
  'full-time': 'Full-time',
  'part-time': 'Part-time',
};

export const workModeLabelMap: Record<string, string> = {
  remote: 'Remote',
  hybrid: 'Hybrid',
  'on-site': 'On-site',
};

export const postedWithinOptions = [
  { value: '24h', label: 'Past 24 hours' },
  { value: '7d', label: 'Past week' },
  { value: '30d', label: 'Past month' },
];

export const postedWithinLabels: Record<string, string> = Object.fromEntries(
  postedWithinOptions.map((option) => [option.value, option.label])
);
