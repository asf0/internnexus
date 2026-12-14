/**
 * Country name -> ISO 3166-1 alpha-2 code, for schema.org `addressCountry`.
 *
 * The pipeline stores canonical English country names (see
 * `pipeline/stages/cleanup/location/data/location_constants.json`,
 * `iso2_countries`). The reverse map is built from `Intl.DisplayNames` over
 * every two-letter region code, plus explicit aliases for the pipeline
 * spellings that differ from Intl's CLDR names.
 */

/** Pipeline spellings that differ from `Intl.DisplayNames` (plus common short forms). */
const NAME_ALIASES: Record<string, string> = {
  'antigua and barbuda': 'AG',
  'bosnia and herzegovina': 'BA',
  'democratic republic of the congo': 'CD',
  congo: 'CG',
  "côte d'ivoire": 'CI',
  'cote d’ivoire': 'CI',
  'cote d ivoire': 'CI',
  'hong kong': 'HK',
  'saint kitts and nevis': 'KN',
  'saint lucia': 'LC',
  myanmar: 'MM',
  macau: 'MO',
  palestine: 'PS',
  'sao tome and principe': 'ST',
  turkey: 'TR',
  'trinidad and tobago': 'TT',
  'saint vincent and the grenadines': 'VC',
  'czech republic': 'CZ',
  macedonia: 'MK',
  swaziland: 'SZ',
  usa: 'US',
  'u.s': 'US',
  'u.s.': 'US',
  'u.s.a': 'US',
  'u.s.a.': 'US',
  uk: 'GB',
};

/** Codes `Intl.DisplayNames` names but that are not assigned ISO 3166-1 countries (reserved, obsolete, pseudo). */
const NON_ISO_CODES = new Set(
  'VD RH NH HV DY AC AN BU CP CS DD DG EA EU EZ FX IC NT QO SU TA TP UK UN YD YU ZR ZZ XA XB XC XD XE XF XG XH XI XJ XL XM XN XO XP XQ XR XS XT XU XV XW XX XY XZ'.split(
    ' '
  )
);

let reverseMap: Map<string, string> | null = null;
const codes = new Set<string>();

function normalize(name: string): string {
  return name.trim().replace(/\s+/g, ' ').toLowerCase();
}

function buildReverseMap(): Map<string, string> {
  const map = new Map<string, string>();
  try {
    const display = new Intl.DisplayNames(['en'], { type: 'region' });
    const letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
    for (const a of letters) {
      for (const b of letters) {
        const code = a + b;
        if (NON_ISO_CODES.has(code)) continue;
        let name: string | undefined;
        try {
          name = display.of(code);
        } catch {
          continue;
        }
        // Unassigned codes echo back the code itself.
        // First code wins, so reserved duplicates (UK, FX) never shadow GB, FR.
        if (name && name !== code && !map.has(normalize(name))) map.set(normalize(name), code);
      }
    }
  } catch {
    // Intl.DisplayNames unavailable: aliases only.
  }
  for (const [name, code] of Object.entries(NAME_ALIASES)) map.set(normalize(name), code);
  for (const code of map.values()) codes.add(code);
  return map;
}

/**
 * ISO alpha-2 code for a country value. Returns undefined for empty input and
 * for anything that does not resolve to a valid code (e.g. "Europe", "Remote").
 */
export function countryToIsoCode(country: string | null | undefined): string | undefined {
  const raw = country?.trim();
  if (!raw) return undefined;
  const key = normalize(raw);
  if (key === 'unknown' || key === 'n/a') return undefined;
  reverseMap ??= buildReverseMap();
  if (/^[A-Za-z]{2}$/.test(raw)) {
    const upper = raw.toUpperCase();
    if (codes.has(upper)) return upper;
  }
  return reverseMap.get(key);
}
