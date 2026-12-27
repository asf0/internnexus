import { describe, expect, it } from 'vitest';
import {
  appendVaryHeader,
  estimateMarkdownTokens,
  htmlToMarkdown,
  isMarkdownNegotiablePath,
  toMarkdownInternalPath,
  wantsMarkdown,
} from '@/lib/markdown-negotiation';

describe('wantsMarkdown', () => {
  it.each([
    ['text/markdown', true],
    ['text/markdown; charset=utf-8', true],
    ['text/markdown, */*;q=0.8', true],
    ['text/markdown, text/html;q=0.9', true],
    ['text/html, text/markdown', true],
    ['text/html;q=0.8, text/markdown;q=0.9', true],
    ['text/html, application/xhtml+xml, application/xml;q=0.9, */*;q=0.8', false],
    ['text/html, text/markdown;q=0.5', false],
    ['text/markdown;q=0', false],
    ['*/*', false],
    ['application/json', false],
    ['', false],
    [null, false],
  ])('Accept: %s -> %s', (accept, expected) => {
    expect(wantsMarkdown(accept)).toBe(expected);
  });
});

describe('isMarkdownNegotiablePath', () => {
  it.each([
    ['/', true],
    ['/about', true],
    ['/privacy', true],
    ['/terms', true],
    ['/companies', true],
    ['/companies/acme', true],
    ['/categories', true],
    ['/categories/software-engineering', true],
    ['/jobs/592cd08b-1902-4518-8473-66f58d386052', true],
    ['/jobs/123/extra', false],
    ['/companies/acme/extra', false],
    ['/admin', false],
    ['/admin/jobs', false],
    ['/api/jobs/123', false],
    ['/profile', false],
    ['/settings', false],
    ['/robots.txt', false],
    ['/sitemap.xml', false],
    ['/sitemap-index.xml', false],
    ['/sitemap/0.xml', false],
    ['/llms.txt', false],
    ['/md', false],
    ['/md/about', false],
  ])('%s -> %s', (pathname, expected) => {
    expect(isMarkdownNegotiablePath(pathname)).toBe(expected);
  });
});

describe('toMarkdownInternalPath', () => {
  it('maps root and subpaths under /md', () => {
    expect(toMarkdownInternalPath('/')).toBe('/md');
    expect(toMarkdownInternalPath('/about')).toBe('/md/about');
    expect(toMarkdownInternalPath('/jobs/abc/')).toBe('/md/jobs/abc');
  });
});

describe('appendVaryHeader', () => {
  it('appends without duplicating and preserves wildcard', () => {
    expect(appendVaryHeader(null, 'Accept')).toBe('Accept');
    expect(appendVaryHeader('Accept-Encoding', 'Accept')).toBe('Accept-Encoding, Accept');
    expect(appendVaryHeader('Accept-Encoding, accept', 'Accept')).toBe('Accept-Encoding, accept');
    expect(appendVaryHeader('*', 'Accept')).toBe('*');
  });
});

describe('estimateMarkdownTokens', () => {
  it('returns 0 for empty content and positive count otherwise', () => {
    expect(estimateMarkdownTokens('   ')).toBe(0);
    expect(estimateMarkdownTokens('# InternNexus')).toBeGreaterThan(0);
  });
});

describe('htmlToMarkdown', () => {
  it('converts headings, paragraphs, lists, emphasis, links, and strips scripts', () => {
    const html = `
      <script>alert(1)</script>
      <h2>About the Role</h2>
      <p>Build <strong>great</strong> systems at <a href="https://example.com">Acme &amp; Co</a>.</p>
      <ul>
        <li>Write <em>clean</em> TypeScript</li>
        <li>Use <code>Next.js</code></li>
      </ul>
    `;
    const md = htmlToMarkdown(html);
    expect(md).not.toContain('alert(1)');
    expect(md).toContain('### About the Role');
    expect(md).toContain('Build **great** systems at [Acme & Co](https://example.com).');
    expect(md).toContain('- Write *clean* TypeScript');
    expect(md).toContain('- Use `Next.js`');
  });
});
