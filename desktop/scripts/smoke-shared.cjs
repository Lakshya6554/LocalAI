const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { _electron: electron, chromium } = require('playwright-core');

const origin = process.env.LOCALAI_BACKEND_URL || 'http://127.0.0.1:8765';
const desktop = path.resolve(__dirname, '..');
const fixtureName = process.env.LOCALAI_SMOKE_MOUNT || 'travel';
const question = 'What is the submission deadline in deadline.txt?';

async function verifyAnswer(page) {
  const composer = page.getByRole('textbox', { name: 'Ask about your files' });
  await composer.fill(question);
  await composer.press('Enter');
  const answer = page.getByRole('article', { name: 'LocalAI answer' }).last();
  await answer.getByRole('button', { name: /Source \d+: deadline\.txt/ }).waitFor({ timeout: 180000 });
  await answer.getByText(/14 days/).waitFor();
  return answer;
}

async function verifySharedBackend() {
  const deadline = Date.now() + 45_000;
  let health;
  do {
    try {
      const response = await fetch(`${origin}/api/health`);
      health = await response.json();
      if (response.ok && health.ready) break;
    } catch (error) { health = { error: error.message }; }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  } while (Date.now() < deadline);
  assert.deepEqual(health, { ready: true });
  const blocked = await fetch(`${origin}/api/engine`, {
    method: 'POST', headers: { Origin: 'http://example.test', 'Content-Type': 'application/json', 'X-LocalAI-Client': '1' },
    body: JSON.stringify({ action: 'status' }),
  });
  assert.equal(blocked.status, 403);

  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'localai-shared-'));
  const app = await electron.launch({
    executablePath: require('electron'), args: [desktop],
    env: { ...process.env, LOCALAI_BACKEND_URL: origin, LOCALAI_PROFILE: profile },
  });
  let chrome;
  try {
    const desktopPage = await app.firstWindow();
    let browser;
    if (process.env.LOCALAI_SMOKE_CHROME) {
      chrome = await chromium.launch({ executablePath: process.env.LOCALAI_SMOKE_CHROME });
      browser = await chrome.newPage();
      await browser.goto(origin);
    } else {
      const browserWindow = app.waitForEvent('window');
      await app.evaluate(({ BrowserWindow }, url) => {
        const browser = new BrowserWindow({ webPreferences: { sandbox: true, nodeIntegration: false } });
        return browser.loadURL(url);
      }, origin);
      browser = await browserWindow;
    }
    assert.equal(await browser.evaluate(() => typeof window.localAI), 'undefined');
    await browser.getByRole('button', { name: 'Local workspace' }).click();
    const workspace = browser.getByRole('dialog', { name: 'Workspace' });
    const mountedFolder = workspace.getByRole('combobox', { name: 'Mounted folder' });
    await mountedFolder.waitFor();
    if (await mountedFolder.getByRole('option', { name: fixtureName, exact: true }).count()) {
      await mountedFolder.selectOption({ label: fixtureName });
      await workspace.getByRole('button', { name: 'Add folder' }).click();
      await workspace.getByText(fixtureName, { exact: true }).last().waitFor();
    }
    await workspace.getByRole('button', { name: 'Index files' }).click();
    await workspace.getByText('Indexing files…').waitFor({ state: 'hidden', timeout: 180000 });
    await workspace.getByText('2 Indexed', { exact: true }).waitFor();
    await workspace.getByRole('button', { name: 'Close' }).click();

    const browserAnswer = await verifyAnswer(browser);
    await browserAnswer.getByRole('button', { name: /Source \d+: deadline\.txt/ }).click();
    const preview = browser.locator('#source-preview');
    await preview.getByText(/submitted within 14 days/).waitFor();
    await preview.getByRole('button', { name: 'Download original file' }).waitFor();
    const backendStatus = await fetch(`${origin}/api/engine`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-LocalAI-Client': '1' },
      body: JSON.stringify({ action: 'status' }),
    }).then((reply) => reply.json());
    const folder = backendStatus.status.folders.find((entry) => entry.name === fixtureName);
    assert.ok(folder);
    const source = await fetch(`${origin}/api/source?${new URLSearchParams({ path: `${folder.path}/deadline.txt` })}`);
    assert.match(source.headers.get('content-disposition'), /^attachment/);
    assert.match(await source.text(), /submitted within 14 days/);

    await desktopPage.reload();
    await desktopPage.getByText('Local model · qwen2.5:1.5b').waitFor();
    await desktopPage.getByRole('button', { name: 'Local workspace' }).click();
    const shared = desktopPage.getByRole('dialog', { name: 'Workspace' });
    await shared.getByText('2 Indexed', { exact: true }).waitFor();
    await shared.getByRole('button', { name: 'Close' }).click();
    await verifyAnswer(desktopPage);
    console.log('Browser and Electron indexed and answered from the same mounted workspace.');
  } finally {
    await chrome?.close();
    await app.close();
  }
}

verifySharedBackend().catch((error) => { console.error(error); process.exitCode = 1; });
