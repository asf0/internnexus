import { describe, expect, it } from 'vitest';
import { buildJobMetaDescription, htmlToPlainText, truncateAtWord } from '@/lib/meta-description';

describe('htmlToPlainText', () => {
  it('strips tags without gluing words and decodes entities', () => {
    expect(htmlToPlainText('<p>R&amp;D</p><p>Team&nbsp;lead&#33; &#x41;</p>line<br>break')).toBe(
      'R&D Team lead! A line break'
    );
  });
  it('collapses whitespace and leaves unknown entities', () => {
    expect(htmlToPlainText('a \n\n  b &bogus; c')).toBe('a b &bogus; c');
  });
});

describe('truncateAtWord', () => {
  it('cuts at a word boundary with an ellipsis', () => {
    const out = truncateAtWord('alpha beta gamma delta', 14);
    expect(out).toBe('alpha beta…');
    expect(out.length).toBeLessThanOrEqual(14);
  });
  it('does not split a surrogate pair when there is no space', () => {
    const out = truncateAtWord('😀'.repeat(20), 10);
    expect(out.endsWith('…')).toBe(true);
    expect(out).not.toMatch(/[\ud800-\udbff]…$/);
    expect(out.length).toBeLessThanOrEqual(10);
  });
  it('returns short text unchanged', () => {
    expect(truncateAtWord('short', 20)).toBe('short');
  });
});

describe('buildJobMetaDescription', () => {
  it('includes context and stays within limit', () => {
    const out = buildJobMetaDescription({
      title: 'Intern',
      company: 'Acme',
      location: 'Berlin',
      typeLabel: 'Internship',
      modeLabel: 'Remote',
      descriptionHtml: `<p>${'word '.repeat(80)}</p>`,
    });
    expect(out.startsWith('Intern at Acme — Berlin. Internship · Remote. word')).toBe(true);
    expect(out.length).toBeLessThanOrEqual(160);
    expect(out.endsWith('…')).toBe(true);
  });
  it('skips missing parts', () => {
    expect(buildJobMetaDescription({ title: 'Intern' })).toBe('Intern.');
    expect(
      buildJobMetaDescription({ title: 'Intern', company: 'Acme', descriptionHtml: '<p>Hi</p>' })
    ).toBe('Intern at Acme. Hi');
  });
  it('does not double a trailing period in the head', () => {
    const out = buildJobMetaDescription({
      title: 'Intern',
      company: 'Acme',
      location: 'Washington, D.C.',
    });
    expect(out).toBe('Intern at Acme — Washington, D.C.');
    expect(buildJobMetaDescription({ title: 'Intern?' })).toBe('Intern?');
  });
});
