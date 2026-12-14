/** Icon set shared by `app/icon.tsx` (ids) and `app/manifest.ts` (URLs). All under `/icon/`. */

export interface AppIconSpec {
  readonly id: string;
  readonly size: number;
  readonly maskable: boolean;
}

export const APP_ICONS: readonly AppIconSpec[] = [
  { id: '32', size: 32, maskable: false },
  { id: '192', size: 192, maskable: false },
  { id: '512', size: 512, maskable: false },
  { id: 'maskable', size: 512, maskable: true },
];

export const iconUrl = (spec: AppIconSpec) => `/icon/${spec.id}`;

/** Maskable icons keep content inside the central 80% safe zone; glyph is scaled to fit. */
export function iconGlyphSize(spec: AppIconSpec): number {
  return Math.round(spec.size * (spec.maskable ? 0.36 : 0.625));
}
