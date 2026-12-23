import { test, expect } from './runner';

/*
 * A block comment that mentions expect(list).toHaveCount(99); must be ignored.
 */
test('adding a todo', async ({ page }) => {
  const list = page.locator('.todo');
  // await expect(list).toHaveCount(2);
  await expect(list).toHaveCount(3);
  await expect(list.first()).toHaveText('Buy milk (2 litres, semi-skimmed)', { timeout: 500 });
  await expect(page.locator('.summary')).toHaveText(`${3} left`);
  expect(await list.allTextContents()).toContain("Call \"Sam\"");
  expect(titles).toHaveLength(titles.length);
  expect(done).not.toBe(true);
  expect(isDone('Buy milk, eggs')).toBe(
    false,
  );
  const ratio = total / 2; expect(ratio).toBe(1.5);
  const quoted = /it's (not) done/.test(title); expect(quoted).toBe(false);
});
