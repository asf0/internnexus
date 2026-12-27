import type { NextRequest } from 'next/server';
import { estimateMarkdownTokens } from '@/lib/markdown-negotiation';
import { renderMarkdownPage } from '@/lib/markdown-pages';

export const dynamic = 'force-dynamic';

interface MarkdownRouteContext {
  params: Promise<{ slug?: string[] }>;
}

/**
 * Internal target for `Accept: text/markdown` content negotiation rewritten
 * from `proxy.ts`. Serves clean Markdown for public HTML routes.
 */
export async function GET(request: NextRequest, context: MarkdownRouteContext): Promise<Response> {
  const { slug } = await context.params;
  const result = await renderMarkdownPage(slug, request.nextUrl.searchParams);

  if (result.redirectTo) {
    return new Response(null, {
      status: result.status,
      headers: {
        Location: result.redirectTo,
        Vary: 'Accept',
      },
    });
  }

  return new Response(result.markdown, {
    status: result.status,
    headers: {
      'Content-Type': 'text/markdown; charset=utf-8',
      'Cache-Control': result.cacheControl ?? 'public, max-age=0, must-revalidate',
      Vary: 'Accept',
      'x-markdown-tokens': String(estimateMarkdownTokens(result.markdown)),
    },
  });
}
