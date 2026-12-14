import { ImageResponse } from 'next/og';
import { NextResponse, type NextRequest } from 'next/server';
import { resolveOgText } from '@/lib/og-signature';

// A stable, addressable OG image. Unlike a file-convention
// `opengraph-image.tsx`, this is referenced explicitly from metadata and so is
// not dropped when a page (or layout) overrides `openGraph`.
export const OG_IMAGE_PATH = '/og';
export const OG_IMAGE_ALT = 'InternNexus — Search internships and entry-level jobs';
export const OG_IMAGE_SIZE = {
  width: 1200,
  height: 630,
};

export function GET(request: NextRequest): ImageResponse | NextResponse {
  // Only signed text is rendered; anything else gets the default card.
  const { title, subtitle } = resolveOgText(request.nextUrl.searchParams);
  // Unsigned or junk query strings would each cost a full render and bypass
  // the edge cache (keyed on the full URL). Send them to the one plain card.
  if (!title && request.nextUrl.search) {
    // Relative Location: behind the tunnel the request origin can be the
    // container's internal address.
    return new NextResponse(null, { status: 308, headers: { Location: OG_IMAGE_PATH } });
  }
  return new ImageResponse(
    <div
      style={{
        width: '100%',
        height: '100%',
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'center',
        padding: '80px',
        background: '#0f172a',
        color: '#ffffff',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 24 }}>
        <div
          style={{
            width: 88,
            height: 88,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            borderRadius: 20,
            background: '#2563eb',
            color: '#ffffff',
            fontSize: 48,
            fontWeight: 700,
            letterSpacing: -2,
          }}
        >
          IN
        </div>
        <div style={{ fontSize: 64, fontWeight: 700, letterSpacing: -2 }}>InternNexus</div>
      </div>
      {/* Satori requires display:flex on every div with more than one child. */}
      <div
        style={{ display: 'flex', marginTop: 40, fontSize: 40, color: '#cbd5e1', lineHeight: 1.3 }}
      >
        {title ? (
          <div style={{ display: 'flex', flexDirection: 'column' }}>
            <div
              style={{
                display: 'flex',
                fontSize: 48,
                fontWeight: 700,
                color: '#ffffff',
                maxHeight: 240,
                overflow: 'hidden',
              }}
            >
              {title}
            </div>
            {subtitle && (
              <div
                style={{
                  display: 'flex',
                  marginTop: 16,
                  fontSize: 30,
                  maxHeight: 100,
                  overflow: 'hidden',
                }}
              >
                {subtitle}
              </div>
            )}
          </div>
        ) : (
          'Search internships and entry-level roles from company career sites.'
        )}
      </div>
    </div>,
    { ...OG_IMAGE_SIZE }
  );
}
