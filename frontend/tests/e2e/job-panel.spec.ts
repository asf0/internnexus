import { expect, test, type Page } from '@playwright/test';
import { preparePage } from './support/quality';

const heading = 'job-detail-title';

/** Server renders the router asks for after the first load. */
function countServerRenders(page: Page) {
  const urls: string[] = [];
  page.on('request', (request) => {
    if (request.headers()['rsc'] && !request.headers()['next-router-prefetch']) {
      urls.push(request.url());
    }
  });
  return urls;
}

async function openHome(page: Page, path = '/') {
  await page.goto(path);
  await expect(page.getByRole('heading', { name: 'Latest roles' })).toBeVisible();
}

const card = (page: Page, title: string) => page.getByRole('link', { name: title });
const panel = (page: Page, title: string) =>
  page.locator(`#${heading}:visible`, { hasText: title });

/** Clicks a job until hydration has attached the handler. */
async function openJob(page: Page, title: string) {
  await expect(async () => {
    await card(page, title).click();
    await expect(panel(page, title)).toBeVisible({ timeout: 1_000 });
  }).toPass();
}

test.describe('job detail panel', () => {
  test.beforeEach(async ({ page }) => preparePage(page));

  test('opens, switches and closes with Back and Forward without server renders', async ({
    page,
  }, testInfo) => {
    test.skip(testInfo.project.name !== 'desktop-chromium', 'The side panel is desktop-only');
    await openHome(page);
    const renders = countServerRenders(page);

    await openJob(page, 'Frontend Engineering Intern');
    await openJob(page, 'Data Science Intern');
    await expect(page).toHaveURL(/selected=data-science-intern/);

    await page.goBack();
    await expect(panel(page, 'Frontend Engineering Intern')).toBeVisible();
    await page.goBack();
    await expect(page.locator(`#${heading}:visible`)).toHaveCount(0);
    await expect(page).toHaveURL(/\/$/);
    await page.goForward();
    await expect(panel(page, 'Frontend Engineering Intern')).toBeVisible();

    expect(renders).toEqual([]);
  });

  test('typed search and Back keep working after a job was opened', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'desktop-chromium', 'One viewport is sufficient');
    await openHome(page);
    await openJob(page, 'Frontend Engineering Intern');

    const search = page.getByRole('textbox', { name: 'Search jobs...' });
    await search.pressSequentially('python');
    // The toolbar drops `selected`: the job is not carried into the new results.
    await expect(page).toHaveURL(/\/\?search=python$/);
    await expect(page.locator(`#${heading}:visible`)).toHaveCount(0);

    // Enter on the applied search must not leave the toolbar deaf to Back.
    await search.press('Enter');
    await openJob(page, 'Data Science Intern');
    await search.fill('java');
    await expect(page).toHaveURL(/\/\?search=java$/);
    await page.goBack();
    await expect(page).toHaveURL(/\/\?search=python$/);
    await expect(search).toHaveValue('python');
  });

  test('switching jobs keeps the scroll position and the focus', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'desktop-chromium', 'The side panel is desktop-only');
    await openHome(page);
    // Far enough apart that focusing the first card would scroll to it.
    await page.addStyleTag({ content: 'article { margin-bottom: 1500px !important; }' });
    await openJob(page, 'Frontend Engineering Intern');

    const next = card(page, 'Data Science Intern');
    await next.scrollIntoViewIfNeeded();
    const scrollY = await page.evaluate(() => window.scrollY);
    expect(scrollY).toBeGreaterThan(0);
    await next.click();
    await expect(panel(page, 'Data Science Intern')).toBeVisible();
    await expect(next).toBeFocused();
    expect(await page.evaluate(() => window.scrollY)).toBe(scrollY);

    await page.keyboard.press('Escape');
    await expect(page.locator(`#${heading}:visible`)).toHaveCount(0);
    expect(await page.evaluate(() => window.scrollY)).toBe(scrollY);
  });

  test('the mobile dialog takes the focus and gives it back', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile-chromium', 'The dialog is mobile-only');
    await openHome(page);
    const job = card(page, 'Data Science Intern');
    await expect(async () => {
      await job.focus();
      await job.press('Enter');
      await expect(page.getByRole('dialog')).toBeVisible({ timeout: 1_000 });
    }).toPass();
    const scrollY = await page.evaluate(() => window.scrollY);
    await expect(page.getByRole('button', { name: 'Close job details' })).toBeFocused();

    await page.goBack();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(job).toBeFocused();
    expect(await page.evaluate(() => window.scrollY)).toBe(scrollY);
  });
});
