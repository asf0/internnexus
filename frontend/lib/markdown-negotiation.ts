/**
 * HTTP content negotiation (`Accept: text/markdown`) helpers and HTML-to-Markdown
 * conversion for public pages served to AI agents.
 */

const STATIC_NEGOTIABLE_PATHS = new Set([
  '/',
  '/about',
  '/privacy',
  '/terms',
  '/companies',
  '/categories',
]);

const SINGLE_SEGMENT_PREFIXES = ['/jobs/', '/companies/', '/categories/'];

function parseQuality(params: string[]): number {
  for (const raw of params) {
    const [key, value] = raw.split('=').map((part) => part.trim());
    if (key?.toLowerCase() !== 'q') continue;
    if (value === undefined) return 0;
    const parsed = Number(value);
    if (!Number.isFinite(parsed) || parsed < 0 || parsed > 1) return 0;
    return parsed;
  }
  return 1;
}

/**
 * True when an HTTP `Accept` header explicitly requests `text/markdown` with
 * non-zero quality and at least the quality of `text/html`.
 *
 * Browsers (`text/html, ... , *\/*;q=0.8`) and generic clients (`*\/*` or no
 * header) return false so HTML remains the default.
 */
export function wantsMarkdown(acceptHeader: string | null | undefined): boolean {
  if (!acceptHeader) return false;

  let markdownQ = 0;
  let htmlQ = 0;

  for (const item of acceptHeader.split(',')) {
    const parts = item
      .split(';')
      .map((part) => part.trim())
      .filter(Boolean);
    const mediaType = parts[0]?.toLowerCase();
    if (!mediaType) continue;

    const q = parseQuality(parts.slice(1));
    if (mediaType === 'text/markdown') {
      markdownQ = Math.max(markdownQ, q);
    } else if (mediaType === 'text/html') {
      htmlQ = Math.max(htmlQ, q);
    }
  }

  return markdownQ > 0 && markdownQ >= htmlQ;
}

/** True for public HTML routes that have a Markdown representation. */
export function isMarkdownNegotiablePath(pathname: string): boolean {
  const normalized = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
  if (STATIC_NEGOTIABLE_PATHS.has(normalized)) return true;

  for (const prefix of SINGLE_SEGMENT_PREFIXES) {
    if (!normalized.startsWith(prefix)) continue;
    const rest = normalized.slice(prefix.length);
    if (rest.length > 0 && !rest.includes('/')) return true;
  }

  return false;
}

/** Map a negotiable public path to the internal `/md` route handler path. */
export function toMarkdownInternalPath(pathname: string): string {
  const normalized = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
  return normalized === '/' ? '/md' : `/md${normalized}`;
}

/** Append a header token to a `Vary` header value without duplicating it. */
export function appendVaryHeader(existing: string | null | undefined, token: string): string {
  if (!existing || !existing.trim()) return token;
  const parts = existing
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean);
  if (parts.includes('*')) return '*';
  const lower = token.toLowerCase();
  if (parts.some((part) => part.toLowerCase() === lower)) return parts.join(', ');
  return [...parts, token].join(', ');
}

/** Approximate LLM token count for the `x-markdown-tokens` response header. */
export function estimateMarkdownTokens(markdown: string): number {
  const trimmed = markdown.trim();
  if (!trimmed) return 0;
  return Math.max(1, Math.ceil(trimmed.length / 4));
}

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
      ) {
        return match;
      }
      return String.fromCodePoint(code);
    }
  );
}

/**
 * Convert sanitized job-description HTML into clean, readable Markdown while
 * preserving headings, paragraphs, lists, emphasis, and links.
 */
export function htmlToMarkdown(html: string): string {
  if (!html) return '';

  let text = html
    // Remove script/style blocks completely.
    .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '')
    .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, '')
    // Preserve links whose href is http(s).
    .replace(
      /<a\b[^>]*\bhref\s*=\s*(?:"(https?:[^"]+)"|'(https?:[^']+)')[^>]*>([\s\S]*?)<\/a>/gi,
      (_match, dqHref, sqHref, inner) => {
        const href = (dqHref || sqHref || '').trim();
        const label = decodeEntities(String(inner).replace(/<[^>]*>/g, ''))
          .replace(/\s+/g, ' ')
          .trim();
        if (!label) return href;
        return `[${label}](${href})`;
      }
    )
    // Headings -> Markdown headings (bump to at least h2 inside descriptions).
    .replace(/<h([1-6])\b[^>]*>([\s\S]*?)<\/h\1>/gi, (_match, levelStr, inner) => {
      const level = Math.min(6, Math.max(2, Number(levelStr) + 1));
      const content = decodeEntities(String(inner).replace(/<[^>]*>/g, ''))
        .replace(/\s+/g, ' ')
        .trim();
      return content ? `\n\n${'#'.repeat(level)} ${content}\n\n` : '\n\n';
    })
    // Inline emphasis and code.
    .replace(/<(?:strong|b)\b[^>]*>([\s\S]*?)<\/(?:strong|b)>/gi, '**$1**')
    .replace(/<(?:em|i)\b[^>]*>([\s\S]*?)<\/(?:em|i)>/gi, '*$1*')
    .replace(/<code\b[^>]*>([\s\S]*?)<\/code>/gi, '`$1`')
    // List items and line breaks.
    .replace(/<li\b[^>]*>/gi, '\n- ')
    .replace(/<\/li>/gi, '')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(?:p|div|section|article|ul|ol|blockquote|tr)>/gi, '\n\n')
    .replace(/<(?:p|div|section|article|ul|ol|blockquote)\b[^>]*>/gi, '\n\n')
    // Strip any remaining HTML tags.
    .replace(/<[^>]*>/g, '');

  text = decodeEntities(text)
    .replace(/\r\n?/g, '\n')
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n[ \t]+/g, '\n')
    .replace(/\n- +\n+/g, '\n- ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();

  return text;
}
