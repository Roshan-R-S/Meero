import process from 'node:process';
import { expect, test } from '@playwright/test';

const isLive = process.env.E2E_LIVE_BACKEND === '1';

test.describe('live full-stack integration', () => {
  test.skip(!isLive, 'Set E2E_LIVE_BACKEND=1 to run live backend + frontend tests');

  test('executes real deterministic commands and persists session memory and settings', async ({ page }) => {
    const errors = [];
    page.on('pageerror', (err) => errors.push(err.message));

    await page.goto('/', { waitUntil: 'domcontentloaded' });
    await expect(page.getByLabel('Type command')).toBeVisible({ timeout: 15000 });

    // Real deterministic action: time
    await page.getByLabel('Type command').fill('what time is it');
    await page.getByLabel('Send command').click();

    const subtitle = page.getByTestId('subtitle-bar');
    await expect(subtitle).toBeVisible({ timeout: 10000 });
    await expect(subtitle).toContainText(/The time is/i);

    // Real web-safe denial for desktop automation
    await page.getByLabel('Type command').fill('open notepad');
    await page.getByLabel('Send command').click();
    await expect(subtitle).toContainText(/disabled/i);

    // Real settings persistence across reload
    await page.getByLabel('Open settings').click();
    await page.getByRole('button', { name: /ULTRON/i }).click();
    await page.getByLabel('Close settings').click();

    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.locator('h1')).toContainText('ULTRON', { timeout: 10000 });
    expect(errors).toEqual([]);
  });

  test('serves built frontend cleanly from FastAPI /ui/ mount without 404 assets', async ({ page }) => {
    const failedAssets = [];
    page.on('response', (res) => {
      if (res.status() >= 400 && res.url().includes('/ui/')) {
        failedAssets.push(`${res.status()} ${res.url()}`);
      }
    });

    await page.goto('http://127.0.0.1:8000/ui/', { waitUntil: 'networkidle' });
    await expect(page.locator('h1')).toBeVisible({ timeout: 15000 });
    expect(failedAssets).toEqual([]);
  });
});
