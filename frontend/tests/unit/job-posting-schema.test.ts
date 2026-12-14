import { describe, expect, it } from 'vitest';
import {
  buildJobPostingJsonLd,
  jobPostingEmploymentType,
  type JobPostingInput,
} from '@/lib/job-posting-schema';
import { toSafeJsonLd } from '@/lib/security/jsonld';

const base: JobPostingInput = {
  id: 'abc',
  source: 'greenhouse',
  title: 'Software Intern',
  company: 'Acme',
  location: 'Berlin, Germany',
  city: 'Berlin',
  state: null,
  country: 'Germany',
  job_type: 'internship',
  work_mode: 'on_site',
  posted_at: '2026-01-01T00:00:00Z',
  description_html: '<p>Build <strong>things</strong> &amp; more</p>',
};

function build(job: JobPostingInput): Record<string, unknown> {
  const ld = buildJobPostingJsonLd(job);
  if (!ld) throw new Error('expected JobPosting');
  return ld;
}

describe('jobPostingEmploymentType', () => {
  it('maps backend job types to schema.org employmentType enums', () => {
    expect(jobPostingEmploymentType('internship')).toBe('INTERN');
    expect(jobPostingEmploymentType('full_time')).toBe('FULL_TIME');
    expect(jobPostingEmploymentType('part_time')).toBe('PART_TIME');
  });

  it('is case-insensitive and falls back to OTHER for unknown values', () => {
    expect(jobPostingEmploymentType('FULL_TIME')).toBe('FULL_TIME');
    expect(jobPostingEmploymentType('contract')).toBe('OTHER');
    expect(jobPostingEmploymentType(null)).toBe('OTHER');
  });
});

describe('buildJobPostingJsonLd', () => {
  it('builds an onsite posting with ISO country, no validThrough, directApply false', () => {
    const ld = build(base);
    expect(ld.directApply).toBe(false);
    expect('validThrough' in ld).toBe(false);
    expect(ld.jobLocation).toEqual({
      '@type': 'Place',
      address: { '@type': 'PostalAddress', addressLocality: 'Berlin', addressCountry: 'DE' },
    });
    expect('jobLocationType' in ld).toBe(false);
    expect('applicantLocationRequirements' in ld).toBe(false);
    expect(ld.description).toBe(base.description_html);
  });

  it('marks remote jobs as TELECOMMUTE with applicant country', () => {
    const ld = build({ ...base, work_mode: 'remote', country: 'United States' });
    expect(ld.jobLocationType).toBe('TELECOMMUTE');
    expect(ld.applicantLocationRequirements).toEqual({ '@type': 'Country', name: 'US' });
  });

  it('does not use "Remote" as a locality for remote jobs', () => {
    const ld = build({
      ...base,
      work_mode: 'remote',
      city: null,
      location: 'Remote',
    });
    expect(ld.jobLocation).toEqual({
      '@type': 'Place',
      address: { '@type': 'PostalAddress', addressCountry: 'DE' },
    });
  });

  it('keeps hybrid to jobLocation only', () => {
    const ld = build({ ...base, work_mode: 'hybrid' });
    expect('jobLocationType' in ld).toBe(false);
    expect(ld.jobLocation).toBeDefined();
  });

  it('does not default unknown country to US', () => {
    const ld = build({ ...base, country: null, city: null, location: 'Somewhere' });
    expect(ld.jobLocation).toEqual({
      '@type': 'Place',
      address: { '@type': 'PostalAddress', addressLocality: 'Somewhere' },
    });
  });

  it('remote with unknown country still TELECOMMUTE without applicantLocationRequirements', () => {
    const ld = build({ ...base, work_mode: 'remote', country: null });
    expect(ld.jobLocationType).toBe('TELECOMMUTE');
    expect('applicantLocationRequirements' in ld).toBe(false);
  });

  it('returns null when there is neither jobLocation nor applicantLocationRequirements', () => {
    const none = { ...base, country: null, city: null, state: null, location: ' ' };
    expect(buildJobPostingJsonLd(none)).toBeNull();
    expect(buildJobPostingJsonLd({ ...none, work_mode: 'remote', location: 'Remote' })).toBeNull();
  });

  it('treats an unmappable country as absent', () => {
    const noCity = { ...base, city: null, location: ' ', country: 'Europe' };
    expect(buildJobPostingJsonLd(noCity)).toBeNull();
    expect(buildJobPostingJsonLd({ ...noCity, work_mode: 'remote' })).toBeNull();
    const ld = build({ ...base, country: 'Europe' });
    expect(ld.jobLocation).toEqual({
      '@type': 'Place',
      address: { '@type': 'PostalAddress', addressLocality: 'Berlin' },
    });
  });

  it('stays safe inside a script tag', () => {
    const out = toSafeJsonLd(build({ ...base, description_html: '</script><script>x</script>' }));
    expect(out).not.toContain('<');
    expect(out).not.toContain('>');
  });
});

describe('buildJobPostingJsonLd required properties', () => {
  it('returns null without a posting date (datePosted is required)', () => {
    expect(buildJobPostingJsonLd({ ...base, posted_at: null })).toBeNull();
  });

  it.each(['', '   ', '<p> </p>', '<p>&nbsp;</p>'])(
    'returns null for an empty description %j',
    (description_html) => {
      expect(buildJobPostingJsonLd({ ...base, description_html })).toBeNull();
    }
  );

  it.each(['Remote', 'Remote - US', 'Hybrid', 'Multiple Locations', 'Anywhere'])(
    'never uses the arrangement %j as a locality, even when work_mode is unknown',
    (location) => {
      const ld = build({ ...base, city: null, location, work_mode: null });
      expect(ld.jobLocation).toEqual({
        '@type': 'Place',
        address: { '@type': 'PostalAddress', addressCountry: 'DE' },
      });
    }
  );

  it('keeps a real free-text location as the locality when city is missing', () => {
    const ld = build({ ...base, city: null, location: 'Munich' });
    expect(ld.jobLocation).toMatchObject({ address: { addressLocality: 'Munich' } });
  });
});
