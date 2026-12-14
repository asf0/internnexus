import { ImageResponse } from 'next/og';
import { APP_ICONS, iconGlyphSize } from '@/lib/manifest-icons';

export const contentType = 'image/png';

// Served at /icon/<id> (32, 192, 512, maskable); the manifest links the same URLs.
export function generateImageMetadata() {
  return APP_ICONS.map((spec) => ({
    id: spec.id,
    contentType,
    size: { width: spec.size, height: spec.size },
  }));
}

export default async function Icon({ id }: { id: Promise<string | number> }) {
  const iconId = String(await id);
  const spec = APP_ICONS.find((s) => s.id === iconId) ?? APP_ICONS[0];
  return new ImageResponse(
    <div
      style={{
        width: '100%',
        height: '100%',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: '#2563eb',
        color: '#ffffff',
        fontSize: iconGlyphSize(spec),
        fontWeight: 700,
        letterSpacing: -Math.round(spec.size / 32),
      }}
    >
      IN
    </div>,
    { width: spec.size, height: spec.size }
  );
}
