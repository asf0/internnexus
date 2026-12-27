import { z } from 'zod';
import { BackendError, requestBackend, type BackendRequestOptions } from './api.server';

export type AdminResult<T> =
  | { data: T; error?: undefined; status?: undefined }
  | { data?: undefined; error: string; status?: number };

async function runAdminRequest<T>(
  path: string,
  init: RequestInit,
  schema: z.ZodSchema<T> | undefined,
  fallbackError: string,
  options?: BackendRequestOptions
): Promise<AdminResult<T>> {
  try {
    const result = await requestBackend<T>(path, init, schema, options);
    if (result.failure) {
      return {
        error: result.failure.schemaFailure
          ? fallbackError
          : result.failure.message || fallbackError,
        status: result.failure.status,
      };
    }
    return { data: result.data };
  } catch (error) {
    if (error instanceof BackendError) {
      return { error: error.message, status: error.status };
    }
    return { error: fallbackError };
  }
}

export async function fetchAdminEndpoint<T>(
  path: string,
  init: RequestInit = {},
  schema?: z.ZodSchema<T>,
  fallbackError = 'Request failed'
): Promise<AdminResult<T>> {
  return runAdminRequest(path, init, schema, fallbackError);
}

export async function fetchAdminText(
  path: string,
  fallbackError = 'Request failed'
): Promise<AdminResult<string>> {
  return runAdminRequest<string>(path, {}, undefined, fallbackError, { parse: 'text' });
}

export async function fetchAdminData<T>(path: string, schema?: z.ZodSchema<T>): Promise<T | null> {
  try {
    const result = await requestBackend(
      path,
      { headers: { 'Content-Type': 'application/json' } },
      schema
    );
    if (result.failure) {
      return null;
    }
    return result.data;
  } catch {
    return null;
  }
}

export { backendFetch } from './api.server';
