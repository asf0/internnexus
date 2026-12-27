// User-related types
import type { z } from 'zod';
import type {
  CreatedMCPApiKeySchema,
  HomeStateSchema,
  MCPApiKeySchema,
  NotificationItemSchema,
  SavedJobRecordSchema,
  UserProfileSchema,
  UserResumeSchema,
} from '../schemas';

export type UserProfile = z.infer<typeof UserProfileSchema>;

export interface UpdateUserData {
  name?: string | null;
  bio?: string | null;
  phone?: string | null;
  location?: string | null;
  job_title?: string | null;
  company?: string | null;
  industry?: string | null;
  skills?: string[];
  linkedin_url?: string | null;
  portfolio_url?: string | null;
  preferred_locations?: string[];
}

export type UserResume = z.infer<typeof UserResumeSchema>;
export type NotificationItem = z.infer<typeof NotificationItemSchema>;
export type SavedJobRecord = z.infer<typeof SavedJobRecordSchema>;
export type HomeState = z.infer<typeof HomeStateSchema>;
export type MCPApiKey = z.infer<typeof MCPApiKeySchema>;
export type CreatedMCPApiKey = z.infer<typeof CreatedMCPApiKeySchema>;
