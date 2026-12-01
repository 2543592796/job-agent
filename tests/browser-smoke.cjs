// Set PLAYWRIGHT_PACKAGE to a local Playwright installation if it is not on NODE_PATH.
const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const baseURL = process.env.AGENT_URL || 'http://127.0.0.1:8765';

async function smoke() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(baseURL);
    await page.getByRole('heading', { name: '职点迷津', exact: true }).waitFor();
    assert.match(await page.title(), /职点迷津/);
    const question = page.getByRole('textbox', { name: '求职问题' });
    if (await page.getByRole('checkbox', { name: /允许模型辅助对话/ }).count()) {
      await page.getByRole('checkbox', { name: /允许模型辅助对话/ }).check();
    }
    const message = '你好 帮我推荐岗位';
    let first = true;
    await page.route('**/api/chat', async route => {
      if (first) {
        first = false;
        await route.abort('failed');
      } else {
        await new Promise(resolve => setTimeout(resolve, 400));
        await route.continue();
      }
    });
    await question.fill(message);
    await page.getByRole('button', { name: '发送问题' }).click();
    await page.getByRole('alert').getByText(/连接不到求职助手/).waitFor();
    assert.equal(await question.inputValue(), message);
    await page.getByRole('button', { name: '重试发送' }).click();
    await page.getByRole('status').getByText('正在处理你的问题…').waitFor();
    await page.getByRole('log').getByText(/找到 \d+ 个待补证岗位/).waitFor();
    await page.getByRole('link', { name: '查看岗位结果' }).waitFor();
    assert.equal(await page.getByRole('button', { name: /^待补证 \d/ }).getAttribute('aria-pressed'), 'true');
    assert.equal(await question.inputValue(), '');
    await page.unroute('**/api/chat');
    if (await page.getByRole('checkbox', { name: /允许模型辅助对话/ }).count()) {
      await page.getByRole('checkbox', { name: /允许模型辅助对话/ }).uncheck();
    }
    await page.getByRole('combobox', { name: '岗位方向', exact: true }).selectOption('后端');
    await page.getByRole('button', { name: '帮我推荐岗位', exact: true }).click();
    await page.getByRole('log').getByText(/按后端筛选/).waitFor();
    await page.getByText('方向：后端', {exact: true}).waitFor();
    assert.equal(await page.getByRole('heading', { name: '电气设计工程师' }).count(), 0);
    await page.getByRole('button', { name: '使用示例简历' }).click();
    await page.getByRole('status').getByText(/简历已入库/).waitFor();
    await page.getByRole('heading', { name: '暂无推荐岗位' }).waitFor();
    await page.getByRole('button', { name: '确认个人条件' }).click();
    await page.getByRole('heading', { name: '后端开发工程师' }).waitFor();
    await page.getByRole('button', { name: '帮我找校招岗位' }).click();
    await page.getByRole('log').getByText(/按后端、校招筛选/).waitFor();
    await page.getByRole('button', { name: '只看北京' }).click();
    await page.getByRole('log').getByText(/按后端、北京、校招筛选/).waitFor();
    assert.equal(await page.getByRole('heading', { name: '前端开发工程师' }).count(), 0);
    const card = page.locator('article').filter({ hasText: '后端开发工程师' });
    await card.locator('summary').click();
    await card.locator('blockquote').getByText(/FastAPI/).waitFor();
    await card.getByRole('button', { name: '追问这个岗位' }).click();
    await page.getByRole('log').getByText(/后端开发工程师已通过/).waitFor();
    await page.getByRole('textbox', { name: '求职问题' }).fill('什么时候截止？');
    await page.getByRole('button', { name: '发送问题' }).click();
    await page.getByRole('log').getByText(/后端开发工程师：示例截止/).waitFor();
    if (process.env.AGENT_DESKTOP_SCREENSHOT) await page.screenshot({ path: process.env.AGENT_DESKTOP_SCREENSHOT });
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    if (process.env.AGENT_MOBILE_SCREENSHOT) await page.screenshot({ path: process.env.AGENT_MOBILE_SCREENSHOT, fullPage: true });
    await page.reload();
    await page.getByRole('log').getByText(/后端开发工程师：示例截止/).waitFor();
    page.once('dialog', dialog => dialog.accept());
    await page.getByRole('button', { name: '清除会话' }).click();
    await page.getByRole('status').getByText('会话数据已清除。').waitFor();
    await page.getByRole('heading', { name: '暂无推荐岗位' }).waitFor();
    assert.deepEqual(errors, []);
    console.log('PASS: browser resume, confirmation, filtering, evidence, chat, mobile, persistence and clear');

    if (process.env.AGENT_TEST_MODEL_RESUME) {
      await page.locator('input[type=file]').setInputFiles(process.env.AGENT_TEST_MODEL_RESUME);
      await page.getByRole('status').getByText(/简历已入库/).waitFor();
      await page.getByRole('button', { name: '用 AI 识别并筛选岗位' }).click();
      await page.getByRole('log').getByText('AI 模型辅助').waitFor({ timeout: 15000 });
      await page.getByRole('region', {name: 'DeepSeek 检索解读'}).getByRole('button', {name: '后端开发工程师'}).click();
      assert.equal(await page.getByRole('combobox', { name: '岗位方向', exact: true }).inputValue(), '后端');
      assert.equal(await page.getByRole('combobox', { name: '城市', exact: true }).inputValue(), '北京');
      assert.equal(await page.getByRole('button', { name: /^待补证 \d/ }).getAttribute('aria-pressed'), 'true');
      await page.getByRole('button', { name: '确认个人条件' }).click();
      await page.getByRole('heading', { name: '后端开发工程师' }).waitFor();
      assert.equal(await page.getByRole('heading', { name: '前端开发工程师' }).count(), 0);
      assert.deepEqual(errors, []);
      console.log('PASS: live model understood uploaded resume intent, filtered the catalog, and retained the qualification gate');
    }
  } finally {
    await browser.close();
  }
}

smoke().catch(error => { console.error(error); process.exitCode = 1; });
