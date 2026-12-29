import { expect, test } from '@playwright/test';

// Story tags (@LOAN-xxx) map to docs/stories.md. @business = customer-visible outcome,
// @technical = plumbing (routing, lookups, error surfacing). The M4 agent extends this baseline.

test.describe('loan application', () => {
  test('strong applicant is approved @LOAN-101 @business', async ({ page }) => {
    await page.goto('/');
    await page.getByTestId('submit').click();

    await expect(page.getByTestId('decision-outcome')).toHaveText('APPROVED');
    await expect(page.getByTestId('risk-score')).toHaveText('5');
    await expect(page.getByTestId('application-id')).toHaveText(/^APP-[0-9A-F]{10}$/);
  });

  test('under-age applicant is declined by policy @LOAN-102 @business', async ({ page }) => {
    await page.goto('/');
    await page.getByTestId('input-age').fill('17');
    await page.getByTestId('submit').click();

    await expect(page.getByTestId('decision-outcome')).toHaveText('DECLINED');
    await expect(page.getByTestId('decision-reasons')).toContainText('POL-01_MIN_AGE');
  });

  test('submitted application can be found by id @LOAN-105 @technical', async ({ page }) => {
    await page.goto('/');
    await page.getByTestId('input-credit_score').fill('660');
    await page.getByTestId('input-monthly_debt').fill('40000');
    await page.getByTestId('input-employment_status').selectOption('SELF_EMPLOYED');
    await page.getByTestId('submit').click();
    await expect(page.getByTestId('decision-outcome')).toHaveText('REFERRED');
    const id = (await page.getByTestId('application-id').textContent())!.trim();

    await page.reload();
    await page.getByTestId('lookup-id').fill(id);
    await page.getByTestId('lookup').click();
    await expect(page.getByTestId('application-id')).toHaveText(id);
    await expect(page.getByTestId('decision-outcome')).toHaveText('REFERRED');
  });

  test('unknown id surfaces a 404, not a blank screen @LOAN-106 @technical', async ({ page }) => {
    await page.goto('/');
    await page.getByTestId('lookup-id').fill('APP-DOESNOTEXIST');
    await page.getByTestId('lookup').click();
    await expect(page.getByRole('alert')).toContainText('404');
  });
});
