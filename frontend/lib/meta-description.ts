const NAMED_ENTITIES: Record<string, string> = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  nbsp: ' ',
  ndash: '–',
  mdash: '—',
  hellip: '…',
  lsquo: '‘',
  rsquo: '’',
  ldquo: '“',
  rdquo: '”',
  bull: '•',
  middot: '·',
  copy: '©',
  reg: '®',
  trade: '™',
  eacute: 'é',
};

function decodeEntities(value: string): string {
  return value.replace(
    /&(?:#(\d+)|#[xX]([0-9a-fA-F]+)|([a-zA-Z][a-zA-Z0-9]*));/g,
    (match, dec, hex, name) => {
      if (name) return NAMED_ENTITIES[name] ?? NAMED_ENTITIES[name.toLowerCase()] ?? match;
      const code = dec ? Number.parseInt(dec, 10) : Number.parseInt(hex, 16);
      if (
        !Number.isFinite(code) ||
        code <= 0 ||
        code > 0x10ffff ||
        (code >= 0xd800 && code <= 0xdfff)
      )
        return match;
      return String.fromCodePoint(code);
    }
  );
}

/** HTML to single-line plain text: tags removed (block tags become spaces), entities decoded. */
export function htmlToPlainText(html: string): string {
  const spaced = html.replace(/<[^>]*>/g, ' ');
  return decodeEntities(spaced).replace(/\s+/g, ' ').trim();
}

/** Truncate at a word boundary to at most `max` characters, appending an ellipsis if cut. */
export function truncateAtWord(text: string, max: number): string {
  if (text.length <= max) return text;
  let slice = text.slice(0, Math.max(0, max - 1));
  // Never leave half a surrogate pair at the cut.
  if (/[\ud800-\udbff]$/.test(slice)) slice = slice.slice(0, -1);
  const lastSpace = slice.lastIndexOf(' ');
  const base = lastSpace > max * 0.5 ? slice.slice(0, lastSpace) : slice;
  return base.replace(/[\s,;:.\-–—]+$/, '') + '…';
}

export interface JobMetaDescriptionInput {
  title: string;
  company?: string | null;
  location?: string | null;
  /** Human label, e.g. "Internship". */
  typeLabel?: string | null;
  /** Human label, e.g. "Remote". */
  modeLabel?: string | null;
  descriptionHtml?: string | null;
}

/** `{Title} at {Company} — {Location}. {Type} · {Mode}. {snippet}`, at most `max` characters. */
export function buildJobMetaDescription(input: JobMetaDescriptionInput, max = 160): string {
  const clean = (v?: string | null) => (v ? htmlToPlainText(v) : '');
  const title = clean(input.title);
  const company = clean(input.company);
  const location = clean(input.location);
  const facts = [clean(input.typeLabel), clean(input.modeLabel)].filter(Boolean).join(' · ');

  let head = title;
  if (company) head += ` at ${company}`;
  if (location) head += ` — ${location}`;
  if (!/[.!?]$/.test(head)) head += '.';
  if (facts) head += ` ${facts}.`;

  const snippet = input.descriptionHtml ? htmlToPlainText(input.descriptionHtml) : '';
  const room = max - head.length - 1;
  if (!snippet || room < 20) return truncateAtWord(head, max);
  return `${head} ${truncateAtWord(snippet, room)}`;
}
