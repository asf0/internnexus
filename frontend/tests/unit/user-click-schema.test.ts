import { describe, expect, it } from 'vitest';
import { PaginatedResponseSchema, UserClickSchema } from '@/lib/schemas';

describe('UserClickSchema', () => {
  const baseClick = {
    id: '00000000-0000-4000-8000-000000000001',
    job_id: '00000000-0000-4000-8000-000000000002',
    job_title: 'Software Engineer Intern',
    company: 'Acme',
    clicked_at: '2026-06-01T12:00:00Z',
    utm_source: 'internnexus',
    utm_medium: 'web',
    utm_campaign: null,
  };

  it('accepts both non-null and null apply_url in paginated responses', () => {
    const schema = PaginatedResponseSchema(UserClickSchema);
    const parsed = schema.parse({
      items: [
        { ...baseClick, apply_url: 'https://acme.example.com/apply' },
        { ...baseClick, id: '00000000-0000-4000-8000-000000000003', apply_url: null },
      ],
      total: 2,
      page: 1,
      page_size: 20,
      total_pages: 1,
    });

    expect(parsed.items[0].apply_url).toBe('https://acme.example.com/apply');
    expect(parsed.items[1].apply_url).toBeNull();
  });
});
