import { z } from 'zod';

const normalizeOptionalString = (value: unknown): unknown => {
  if (typeof value !== 'string') return value;
  const trimmed = value.trim();
  return trimmed === '' ? null : trimmed;
};

const optionalText = (schema: z.ZodString) =>
  z.preprocess(normalizeOptionalString, schema.nullable().optional());

const safeHttpUrl = z
  .string()
  .trim()
  .max(2048, 'URL must be less than 2048 characters')
  .refine((value) => {
    try {
      const url = new URL(value);
      return (
        (url.protocol === 'http:' || url.protocol === 'https:') && !url.username && !url.password
      );
    } catch {
      return false;
    }
  }, 'Must be a valid HTTP(S) URL without embedded credentials');

export const userProfileSchema = z.object({
  name: optionalText(
    z.string().min(2, 'Name must be at least 2 characters').max(100, 'Name is too long')
  ),
  bio: optionalText(z.string().max(500, 'Bio must be less than 500 characters')),
  phone: optionalText(
    z
      .string()
      .max(32, 'Phone number must be at most 32 characters')
      .regex(/^\+?[\d\s\-().]+$/, 'Invalid phone number format')
  ),
  location: optionalText(z.string().max(100, 'Location must be less than 100 characters')),
  job_title: optionalText(z.string().max(100, 'Job title must be less than 100 characters')),
  company: optionalText(z.string().max(100, 'Company must be less than 100 characters')),
  industry: optionalText(z.string().max(50, 'Industry must be less than 50 characters')),
  skills: z.array(z.string().min(1).max(50)).max(20, 'Maximum 20 skills allowed').default([]),
  linkedin_url: z.preprocess(
    normalizeOptionalString,
    safeHttpUrl
      .refine((value) => {
        try {
          const hostname = new URL(value).hostname.toLowerCase();
          return hostname === 'linkedin.com' || hostname.endsWith('.linkedin.com');
        } catch {
          return false;
        }
      }, 'Must use a LinkedIn hostname')
      .nullable()
      .optional()
  ),
  portfolio_url: z.preprocess(normalizeOptionalString, safeHttpUrl.nullable().optional()),
  preferred_locations: z
    .array(z.string().min(1).max(100))
    .max(10, 'Maximum 10 preferred locations')
    .default([]),
});

export type UserProfileFormData = z.infer<typeof userProfileSchema>;
