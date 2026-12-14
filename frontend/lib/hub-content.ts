/**
 * Pure helpers for company/category hub pages: page-param parsing and the
 * data-derived intro, breakdown and FAQ copy. Nothing here fetches; every
 * sentence is built from numbers the caller got from the backend, and
 * sections are omitted (empty) when the data is missing.
 */

import type { LocationItem } from '@/lib/types/job';
import { formatCategoryLabel } from '@/lib/utils';

export const HUB_JOBS_PER_PAGE = 20;
/** Jobs sampled for the breakdown; the backend caps page_size at 100. */
export const HUB_SAMPLE_SIZE = 100;
/** Backend rejects offsets beyond 100k rows. */
const MAX_HUB_PAGE = 5000;

export type HubPageParam =
  | { status: 'ok'; page: number }
  /** `?page=1`: redirect to the clean URL. */
  | { status: 'clean' }
  /** Malformed or absurd: 404. */
  | { status: 'invalid' };

/**
 * Parse `?page=`. Absent means page 1; `page=1` redirects to the clean URL
 * (one URL per page); anything that is not a plain positive integer 404s
 * rather than silently serving page 1 under a second URL.
 */
export function parseHubPage(raw: string | string[] | undefined): HubPageParam {
  if (raw === undefined) return { status: 'ok', page: 1 };
  if (typeof raw !== 'string' || !/^[1-9]\d{0,4}$/.test(raw)) return { status: 'invalid' };
  const page = Number.parseInt(raw, 10);
  if (page < 1 || page > MAX_HUB_PAGE) return { status: 'invalid' };
  if (page === 1) return { status: 'clean' };
  return { status: 'ok', page };
}

export interface HubJobSample {
  readonly company: string;
  readonly job_category: string | null;
  readonly work_mode: string | null;
  readonly job_type: string | null;
}

export interface Tally {
  readonly value: string;
  readonly count: number;
}

export function tally(values: ReadonlyArray<string | null | undefined>, limit = 5): Tally[] {
  const counts = new Map<string, number>();
  for (const value of values) {
    if (value) counts.set(value, (counts.get(value) ?? 0) + 1);
  }
  return [...counts.entries()]
    .map(([value, count]) => ({ value, count }))
    .sort((a, b) => b.count - a.count || a.value.localeCompare(b.value))
    .slice(0, limit);
}

/** Labels of the busiest top-level locations (countries, else whatever is listed). */
export function topLocations(locations: readonly LocationItem[], limit = 3): Tally[] {
  return [...locations]
    .filter((l) => l.label && l.count > 0)
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label))
    .slice(0, limit)
    .map((l) => ({ value: l.label, count: l.count }));
}

export function topLocationLabels(locations: readonly LocationItem[], limit = 3): string[] {
  return topLocations(locations, limit).map((t) => t.value);
}

export function joinList(items: readonly string[]): string {
  if (items.length <= 1) return items.join('');
  if (items.length === 2) return `${items[0]} and ${items[1]}`;
  return `${items.slice(0, -1).join(', ')}, and ${items[items.length - 1]}`;
}

const plural = (n: number, one: string, many: string) => (n === 1 ? one : many);

const WORK_MODE_LABEL: Record<string, string> = {
  remote: 'remote',
  hybrid: 'hybrid',
  onsite: 'on-site',
  'on-site': 'on-site',
  on_site: 'on-site',
};

const modeLabel = (value: string) =>
  WORK_MODE_LABEL[value.toLowerCase()] ?? value.toLowerCase().replace(/_/g, ' ');

/**
 * Work-mode sentence. Unknown (null) modes count against every claim: "Roles
 * are X" only when every job in a complete sample has mode X; "Many ... roles
 * are X" only when X covers over half of the sampled jobs; otherwise omitted.
 */
function workModePhrase(sample: readonly HubJobSample[], complete: boolean): string | null {
  if (sample.length === 0) return null;
  const all = tally(
    sample.map((j) => j.work_mode),
    Number.POSITIVE_INFINITY
  );
  const known = all.reduce((n, t) => n + t.count, 0);
  if (all.length === 0) return null;
  if (complete && known === sample.length) {
    const labels = [...new Set(all.map((t) => modeLabel(t.value)))];
    return labels.length === 1
      ? `Roles are ${labels[0]}`
      : `Roles are a mix of ${joinList(labels)} work`;
  }
  const top = all[0];
  if (top.count * 2 > sample.length) {
    return `Many ${complete ? '' : 'recent '}roles are ${modeLabel(top.value)}`;
  }
  return null;
}

/** Names the busiest locations; "Most" only when they hold over half of all openings. */
function locationSentence(places: readonly Tally[], total: number, subject: string): string | null {
  if (places.length === 0) return null;
  const names = joinList(places.map((p) => p.value));
  const share = places.reduce((n, p) => n + p.count, 0);
  return share * 2 > total
    ? `Most ${subject} are in ${names}.`
    : `Common locations include ${names}.`;
}

export interface HubSection {
  intro: string;
  /** Related hubs: label plus a count when the sample covers every opening. */
  related: Array<{ label: string; value: string; count: number | null }>;
  faq: Array<{ question: string; answer: string }>;
}

interface BuildArgs {
  total: number;
  sample: readonly HubJobSample[];
  locations: readonly LocationItem[];
}

/** True when the sample covers every opening, so counts are exact. */
const isComplete = (total: number, sample: readonly HubJobSample[]) =>
  total > 0 && sample.length >= total;

function openingsPhrase(total: number): string {
  return `${total} ${plural(total, 'opening', 'openings')}`;
}

export function buildCompanyHubSection(company: string, args: BuildArgs): HubSection | null {
  const { total, sample, locations } = args;
  if (total <= 0) return null;
  const complete = isComplete(total, sample);
  const cats = tally(
    sample.map((j) => j.job_category),
    6
  );
  const places = topLocations(locations);
  const mode = workModePhrase(sample, complete);
  // Exhaustive wording only when every job is categorised and all categories are named.
  const allCats = tally(
    sample.map((j) => j.job_category),
    Number.POSITIVE_INFINITY
  );
  const fullyCategorised = complete && sample.every((j) => j.job_category);
  const catLabels = (n: number) =>
    joinList(cats.slice(0, n).map((c) => formatCategoryLabel(c.value)));

  const parts = [
    `${company} lists ${openingsPhrase(total)} for internships and entry-level roles on InternNexus, collected from its own careers site.`,
  ];
  const placeLine = locationSentence(places, total, 'openings');
  if (placeLine) parts.push(placeLine);
  if (cats.length) {
    parts.push(
      `${fullyCategorised && allCats.length <= 3 ? 'Roles fall in' : 'Common areas include'} ${catLabels(3)}.`
    );
  }
  if (mode) parts.push(`${mode}.`);

  const faq: HubSection['faq'] = [
    {
      question: `How many internships and entry-level jobs does ${company} have open?`,
      answer: `${company} has ${openingsPhrase(total)} listed on InternNexus right now. The count updates as the company's careers site changes.`,
    },
  ];
  if (places.length) {
    faq.push({
      question: `Where are ${company}'s openings located?`,
      answer:
        places.length === 1
          ? `The most common location is ${places[0].value}.`
          : `The most common locations are ${joinList(places.map((p) => p.value))}.`,
    });
  }
  if (cats.length) {
    faq.push({
      question: `What kinds of roles does ${company} hire for?`,
      answer: `${fullyCategorised && allCats.length <= 4 ? 'Openings span' : 'Openings include'} ${catLabels(4)}.`,
    });
  }

  return {
    intro: parts.join(' '),
    related: cats.map((c) => ({
      label: formatCategoryLabel(c.value),
      value: c.value,
      count: complete ? c.count : null,
    })),
    faq,
  };
}

export function buildCategoryHubSection(category: string, args: BuildArgs): HubSection | null {
  const { total, sample, locations } = args;
  if (total <= 0) return null;
  const label = formatCategoryLabel(category);
  const complete = isComplete(total, sample);
  const companies = tally(
    sample.map((j) => j.company),
    8
  );
  const places = topLocations(locations);
  const mode = workModePhrase(sample, complete);

  const parts = [
    `InternNexus lists ${openingsPhrase(total)} in ${label}, aggregated from company career sites.`,
  ];
  if (companies.length) {
    parts.push(
      `${complete ? 'Companies hiring include' : 'Recent openings come from'} ${joinList(companies.slice(0, 3).map((c) => c.value))}.`
    );
  }
  const placeLine = locationSentence(places, total, 'roles');
  if (placeLine) parts.push(placeLine);
  if (mode) parts.push(`${mode}.`);

  const faq: HubSection['faq'] = [
    {
      question: `How many ${label} internships and entry-level jobs are open?`,
      answer: `There are ${openingsPhrase(total)} in ${label} on InternNexus right now.`,
    },
  ];
  if (companies.length) {
    faq.push({
      question: `Which companies are hiring for ${label} roles?`,
      answer: `${complete ? 'Companies with openings include' : 'Among the most recent openings are'} ${joinList(companies.slice(0, 5).map((c) => c.value))}.`,
    });
  }
  if (places.length) {
    faq.push({
      question: `Where are ${label} roles located?`,
      answer:
        places.length === 1
          ? `The most common location is ${places[0].value}.`
          : `The most common locations are ${joinList(places.map((p) => p.value))}.`,
    });
  }

  return {
    intro: parts.join(' '),
    related: companies.map((c) => ({
      label: c.value,
      value: c.value,
      count: complete ? c.count : null,
    })),
    faq,
  };
}
