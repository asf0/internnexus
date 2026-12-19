'use server';

import { AdminMcpKeySchema, PipelineCommandSchema } from '@/lib/schemas';
import { fetchAdminEndpoint, type AdminResult } from '@/lib/admin-api';
import { isUuid } from '@/lib/utils';
import type { AdminMcpKey, PipelineCommand, PipelineTriggerRequest } from './types';

/** Queue a pipeline command; the next pipeline process run claims it. */
export async function triggerPipelineRun(request: PipelineTriggerRequest) {
  return fetchAdminEndpoint<PipelineCommand>(
    '/admin/pipeline-runs/trigger',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
      cache: 'no-store',
    },
    PipelineCommandSchema,
    'Failed to queue the pipeline run'
  );
}

export async function revokeMcpKey(keyId: string): Promise<AdminResult<AdminMcpKey>> {
  if (!isUuid(keyId)) return { error: 'Key not found' };
  return fetchAdminEndpoint<AdminMcpKey>(
    `/admin/mcp-keys/${encodeURIComponent(keyId)}/revoke`,
    { method: 'POST', cache: 'no-store' },
    AdminMcpKeySchema,
    'Failed to revoke the key'
  );
}
