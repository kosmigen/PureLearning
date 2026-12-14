// Exercise the actual production build. No snapshots or audit libraries ship to readers.
const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const baseURL = 'http://127.0.0.1:8833';

async function check(browser, width) {
  const page = await browser.newPage({
    baseURL, viewport: { width, height: 860 }, reducedMotion: 'reduce',
    locale: 'zh-CN', colorScheme: 'light', timezoneId: 'Asia/Shanghai',
  });
  const requests = [];
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => requests.push(new URL(request.url()).pathname));
  page.on('response', response => {
    if (response.status() >= 400 && response.url().startsWith(baseURL))
      errors.push(response.status() + ' ' + response.url());
  });
  const role = (type, name) => page.getByRole(type, { name, exact: true });
  const shot = async name => {
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({
      path: 'reports/current/' + name + '-' + width + '.png',
      animations: 'disabled', caret: 'hide', mask: [page.locator('canvas')],
    });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name);
  };
  page.setDefaultTimeout(15000);
  await page.goto('/');
  await shot('home');
  assert(!requests.includes('/search/search_index.json'));
  assert(!requests.some(path => path.endsWith('caveat-variable.woff2')));
  assert(!requests.some(path => path.endsWith('-funds.js')));
  if (width > 1000) {
    await page.keyboard.press('Control+k');
    const input = role('textbox', '搜索');
    await input.fill('泛型');
    await input.press('ArrowRight');
    await page.locator('.md-search-result__link').first().waitFor();
    await role('button', '博客').click();
    await page.locator('.md-search-result__link[href*="blog/"]').first().waitFor();
    await input.press('Escape');
    assert.equal(requests.filter(path => path === '/search/search_index.json').length, 1);
    await page.locator('.kb-site-navigation').getByText('博客', { exact: true }).click();
    await page.waitForURL('**/blog/');
    await page.locator('.kb-blog-index').waitFor();
  } else {
    await page.locator('header label[for="__drawer"]').first().click();
    await page.locator('.kb-navigation--mobile .kb-mobile-section-title').getByText('文档').click();
    await page.locator('.kb-navigation--mobile a[href*="notes/overview/"]').first().click();
    await page.waitForURL('**/notes/overview/');
  }

  await page.goto('/about/reading/');
  const book = page.getByRole('button', {name: /^翻开《/}).first();
  await book.waitFor();
  await shot('books');
  await book.click();
  await page.getByRole('button', {name: /^翻回《/}).first().waitFor();

  await page.goto('/about/movies/');
  await role('button', '剧照墙').waitFor();
  await shot('movies');
  await role('button', '剧照墙').click();
  await page.getByRole('button', {name: /^查看《/}).first().click();
  await role('button', '关闭').click();

  await page.goto('/about/finance/');
  await role('tabpanel', '总览').waitFor();
  await shot('finance');
  assert(!requests.some(path => /chunk-(Insights|PlanCharts)-/.test(path)));
  for (const name of ['持仓', '配置', '收益', '盈亏', '定投', '总览']) {
    const tab = role('tab', name);
    if (!await tab.count()) continue; // Some panels require sufficient NAV history.
    await tab.click();
    await role('tabpanel', name).waitFor();
    assert((await role('tabpanel', name).innerText()).trim());
  }
  assert.deepEqual(errors, []);
  await page.close();
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH });
  try {
    await fs.mkdir('reports/current', { recursive: true });
    for (const width of [1280, 390]) await check(browser, width);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
