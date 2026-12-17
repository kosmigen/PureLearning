// Exercise the actual production build. No snapshots or audit libraries ship to readers.
const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const baseURL = process.env.KOSMIGEN_TEST_URL || 'http://127.0.0.1:8833/';

async function checkSearch(page, role) {
  // The first title match must work even while the full index is in flight.
  const gate = Promise.withResolvers();
  await page.route('**/search/search_index.json', async route => {
    await gate.promise;
    await route.continue();
  });
  await page.keyboard.press('Control+k');
  const input = role('textbox', '搜索');
  const result = path => page.locator('.md-search-result__link[href*="' + path + '"]').first();
  try {
    await input.fill('泛型');
    await result('generics-in-java').waitFor();
    await page.locator('.kb-search-loading').waitFor();
  } finally {
    gate.resolve();
  }
  await page.locator('.md-search-result[aria-busy="false"] mark').first().waitFor();
  await role('button', '博客').click();
  await result('notes/').waitFor({ state: 'detached' });
  await result('blog/').waitFor();
  await role('button', '技术文档').click();
  await result('notes/').waitFor();
  await input.selectText();
  await page.keyboard.insertText('向量数据库');
  await result('local-rag-vector-db').waitFor();
  await input.fill('检索增强生成');
  await page.locator('.md-search-result__link[href*="llm-and-alignment/retrieval/?h="][href*="RAG"]').first().waitFor();
  await input.evaluate(el => {
    el.dispatchEvent(new CompositionEvent('compositionstart'));
    el.value = '量化';
    el.dispatchEvent(new InputEvent('input', { isComposing: true }));
    el.dispatchEvent(new CompositionEvent('compositionend'));
  });
  await result('infrastructure/quantization/').waitFor();
  await input.press('Escape');
}

async function checkArticle(page, desktop, requests) {
  const python = page.locator('.kb-navigation--desktop label.md-nav__link').filter({ hasText: /^\s*Python\s*$/ });
  if (desktop) await python.click();
  await page.locator('.md-content a[href$="/AI/intro/"]').first().click();
  const lesson = page.locator('.md-content a[href$="/quantization/"]').first();
  await lesson.waitFor();
  if (desktop) assert(await python.evaluate(label => label.control.checked));
  assert(!requests.some(path => path.endsWith('-mermaid.js')));
  await lesson.click();
  const rendered = async () => {
    await page.locator('.kb-diagram > div.mermaid').first().waitFor();
    await page.locator('.arithmatex mjx-container svg').first().waitFor({ state: 'attached' });
    assert.equal(await page.locator('.kb-progress').count(), 1);
    assert.equal(await page.locator('.kb-site-navigation .is-active').getAttribute('data-site-section'), 'docs');
  };
  await rendered();
  assert(requests.some(path => path.endsWith('-mermaid.js')));
  await page.goBack();
  await lesson.waitFor();
  await page.goForward();
  await rendered();
  assert.equal(requests.filter(path => path.endsWith('-mermaid.js')).length, 1);
  assert(await page.evaluate(() => window.__instantCheck === true), 'unexpected full page navigation');
  if (desktop) {
    await page.evaluate(() => scrollTo({ top: 1400, behavior: 'instant' }));
    await page.waitForFunction(() => localStorage.getItem('kosmigen:reading:' + location.pathname));
    // Reopen via a fresh link. Reload can restore the browser's scroll position
    // directly, in which case the reader correctly hides the resume prompt.
    await page.locator('.kb-site-navigation [data-site-section="docs"]').click();
    await page.locator('.md-content a[href$="/AI/intro/"]').first().click();
    await lesson.click();
    await rendered();
    await page.locator('[data-continue]').click();
    await page.waitForFunction(() => scrollY > 500);
  }
}

async function checkDrawerScroll(page) {
  const menu = page.locator('.kb-navigation--mobile');
  await menu.locator('label.md-nav__link').filter({ hasText: /^\s*Python 基础\s*$/ }).tap();
  const list = menu.locator(':scope > .md-nav__list');
  const bounds = await list.boundingBox();
  const start = await page.evaluate(() => scrollY);
  // Swiping a nested link must scroll the drawer. Clicking a link offscreen
  // would let Playwright scroll clipped ancestors and hide this regression.
  const client = await page.context().newCDPSession(page);
  const touch = (type, fraction) => client.send('Input.dispatchTouchEvent', {
    type, touchPoints: fraction == null ? [] : [{
      x: bounds.x + bounds.width / 2, y: bounds.y + bounds.height * fraction,
    }],
  });
  try {
    await touch('touchStart', 0.75);
    for (const y of [0.65, 0.55, 0.45, 0.35]) await touch('touchMove', y);
    await touch('touchEnd');
    await page.waitForFunction(el => el.scrollTop > 100, await list.elementHandle());
    assert.equal(await page.evaluate(() => scrollY), start, 'the page moved behind the drawer');
  } finally {
    await client.detach();
  }
}

async function check(browser, width) {
  const desktop = width >= 1220;
  const page = await browser.newPage({
    baseURL, viewport: { width, height: 860 }, reducedMotion: 'reduce',
    hasTouch: !desktop, isMobile: !desktop,
    locale: 'zh-CN', colorScheme: 'light', timezoneId: 'Asia/Shanghai',
  });
  const requests = [];
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => {
    const url = request.url();
    if (url.startsWith(baseURL)) requests.push('/' + url.slice(baseURL.length).split('?')[0]);
    else if (url.includes('mermaid')) errors.push('external diagram script ' + url);
  });
  // Material matches sitemap URLs including their port. Only substitute the
  // test origin, keeping the published paths, including any mirror prefix.
  await page.route('**/sitemap.xml', async route => {
    const response = await route.fetch();
    const body = (await response.text()).replace(/<loc>https?:\/\/[^/]+/g, '<loc>' + new URL(baseURL).origin);
    await route.fulfill({ response, body });
  });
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
  await page.goto('./');
  await shot('home');
  await page.evaluate(() => { window.__instantCheck = true; });
  assert(!requests.includes('/search/search_index.json'));
  assert(!requests.includes('/search/titles.json'));
  assert(!requests.some(path => path.endsWith('-mobile-docs.json')));
  assert(!requests.some(path => path.endsWith('-home-grainient.js')));
  assert(!requests.some(path => path.endsWith('caveat-variable.woff2')));
  assert(!requests.some(path => path.endsWith('-funds.js')));
  if (desktop) {
    await checkSearch(page, role);
    assert.equal(requests.filter(path => path === '/search/search_index.json').length, 1);
    await page.locator('.kb-site-navigation').getByText('博客', { exact: true }).click();
    await page.waitForURL('**/blog/');
    await page.locator('.kb-blog-index').waitFor();
    await page.locator('.kb-site-navigation [data-site-section="docs"]').click();
  } else {
    const animation = page.waitForResponse(response => response.url().endsWith('-home-grainient.js'));
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    assert((await animation).ok());
    const canvas = page.locator('[data-home-grainient] canvas');
    if (await page.evaluate(() => !!document.createElement('canvas').getContext('webgl2'))) {
      await canvas.waitFor();
      assert.equal(await canvas.evaluate(el => el.getContext('webgl2').getError()), 0);
    }
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await canvas.waitFor({ state: 'detached' });
    await page.locator('header label[for="__drawer"]').first().tap();
    await page.locator('.kb-navigation--mobile .kb-mobile-section-title').getByText('文档').tap();
    await page.locator('.kb-navigation--mobile label.md-nav__link').filter({ hasText: /^\s*Python\s*$/ }).tap();
    await page.locator('.kb-navigation--mobile a[href$="/Python/intro/"]').waitFor();
    assert.equal(requests.filter(path => path.endsWith('-mobile-docs.json')).length, 1);
    await checkDrawerScroll(page);
    await page.locator('.kb-navigation--mobile a[href*="notes/overview/"]').first().click();
  }
  await page.waitForURL('**/notes/overview/');
  await page.locator('.md-content a[href$="/AI/intro/"]').first().waitFor();
  await checkArticle(page, desktop, requests);

  await page.goto('about/reading/');
  const book = page.getByRole('button', {name: /^翻开《/}).first();
  await book.waitFor();
  await shot('books');
  await book.click();
  await page.getByRole('button', {name: /^翻回《/}).first().waitFor();

  await page.goto('about/movies/');
  await role('button', '剧照墙').waitFor();
  await shot('movies');
  await role('button', '剧照墙').click();
  await page.getByRole('button', {name: /^查看《/}).first().click();
  await role('button', '关闭').click();

  await page.goto('about/finance/');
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
