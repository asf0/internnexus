import { BASE_URL } from '@/lib/config';
import { buildLlmsTxt } from '@/lib/llms';
import { getMcpEndpoint } from '@/lib/mcp';

// Read MCP_PUBLIC_URL at request time rather than baking the build-time
// default (`http://localhost:8001/mcp`) into the image during `docker build`.
export const dynamic = 'force-dynamic';

export function GET(): Response {
  const body = buildLlmsTxt({
    baseUrl: BASE_URL,
    mcpEndpoint: getMcpEndpoint(process.env.MCP_PUBLIC_URL),
  });

  return new Response(body, {
    headers: {
      'Content-Type': 'text/plain; charset=utf-8',
      'Cache-Control': 'public, max-age=3600, s-maxage=3600',
    },
  });
}
