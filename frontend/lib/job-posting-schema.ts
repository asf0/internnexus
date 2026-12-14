import { BASE_URL } from '@/lib/config';
import { countryToIsoCode } from '@/lib/country-code';

/**
 * Google's JobPosting `employmentType` accepts a fixed enum. The backend's
 * raw values (`internship`, `full_time`, ...) are not valid members, so they
 * are mapped here; unknown or missing values fall back to OTHER rather than
 * emitting an invalid literal.
 */
const EMPLOYMENT_TYPE_MAP: Record<string, string> = {
  internship: 'INTERN',
  full_time: 'FULL_TIME',
  part_time: 'PART_TIME',
};

export function jobPostingEmploymentType(jobType: string | null | undefined): string {
  if (!jobType) return 'OTHER';
  return EMPLOYMENT_TYPE_MAP[jobType.toLowerCase()] ?? 'OTHER';
}

export interface JobPostingInput {
  id: string;
  source: string;
  title: string;
  company: string;
  location: string;
  city: string | null;
  state: string | null;
  country: string | null;
  job_type: string | null;
  work_mode: string | null;
  posted_at: string | null;
  /** Backend-sanitised HTML. */
  description_html: string;
}

function clean(value: string | null | undefined): string | undefined {
  const trimmed = value?.trim();
  return trimmed ? trimmed : undefined;
}

/**
 * Free-text `location` values that describe an arrangement, not a place
 * ("Remote", "Remote - US", "Hybrid", "Multiple Locations", ...). They must
 * not become `addressLocality`, whatever `work_mode` says (it can be null).
 */
const NOT_A_PLACE =
  /\b(remote|hybrid|on[- ]?site|anywhere|worldwide|global|various|multiple locations?|flexible|tbd|n\/a)\b/i;

function placeText(value: string | null | undefined): string | undefined {
  const cleaned = clean(value);
  return cleaned && !NOT_A_PLACE.test(cleaned) ? cleaned : undefined;
}

/** True when the sanitised HTML has visible text, not just tags/whitespace. */
function hasText(html: string): boolean {
  return /\S/.test(html.replace(/<[^>]*>/g, ' ').replace(/&nbsp;|&#160;/gi, ' '));
}

/**
 * Build the schema.org JobPosting JSON-LD object.
 *
 * - `validThrough` is intentionally omitted: listings have no real expiry
 *   date, and deactivated jobs 404 instead of rendering.
 * - `directApply` is false: the application happens on the employer's own site,
 *   not on InternNexus (signed-out users are sent there directly too).
 * - Remote jobs get `jobLocationType: TELECOMMUTE`, and
 *   `applicantLocationRequirements` when the country is known (Google needs it
 *   for remote eligibility). If the country is unknown we still mark
 *   TELECOMMUTE and keep any `jobLocation` we have.
 * - Address fields that are unknown are omitted; an empty address is not emitted.
 * - Returns `null` when a required property cannot be filled truthfully:
 *   no usable `jobLocation` nor `applicantLocationRequirements`, no
 *   `datePosted`, or an empty description (Google rejects such postings).
 *   The caller should then omit the JobPosting script.
 */
export function buildJobPostingJsonLd(job: JobPostingInput): Record<string, unknown> | null {
  const country = countryToIsoCode(job.country);
  const isRemote = job.work_mode === 'remote';
  if (!job.posted_at || !hasText(job.description_html)) return null;
  const locality = placeText(job.city) ?? placeText(job.location);
  const region = clean(job.state);

  const address = {
    ...(locality ? { addressLocality: locality } : {}),
    ...(region ? { addressRegion: region } : {}),
    ...(country ? { addressCountry: country } : {}),
  };
  const hasAddress = Object.keys(address).length > 0;
  const hasApplicantCountry = isRemote && Boolean(country);
  if (!hasAddress && !hasApplicantCountry) return null;

  return {
    '@context': 'https://schema.org',
    '@type': 'JobPosting',
    title: job.title,
    hiringOrganization: {
      '@type': 'Organization',
      name: job.company,
    },
    ...(hasAddress
      ? { jobLocation: { '@type': 'Place', address: { '@type': 'PostalAddress', ...address } } }
      : {}),
    ...(isRemote ? { jobLocationType: 'TELECOMMUTE' } : {}),
    ...(hasApplicantCountry
      ? { applicantLocationRequirements: { '@type': 'Country', name: country } }
      : {}),
    datePosted: job.posted_at,
    description: job.description_html,
    employmentType: jobPostingEmploymentType(job.job_type),
    identifier: {
      '@type': 'PropertyValue',
      name: job.source,
      value: job.id,
    },
    directApply: false,
    url: `${BASE_URL}/jobs/${job.id}`,
  };
}
