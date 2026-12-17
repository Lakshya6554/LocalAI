const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { _electron: electron } = require('playwright-core');

const desktop = path.resolve(__dirname, '..');
const fixture = path.resolve(desktop, '../tests/fixtures/mvp/travel');
const referenceFixture = path.resolve(desktop, '../tests/fixtures/mvp/reference');

async function smoke() {
  const run = fs.mkdtempSync(path.join(os.tmpdir(), 'localai-desktop-'));
  const workspace = path.join(run, 'workspace');
  const folder = path.join(run, 'travel');
  const reference = path.join(run, 'reference');
  fs.cpSync(fixture, folder, { recursive: true });
  fs.cpSync(referenceFixture, reference, { recursive: true });
  const cache = process.env.LOCALAI_SMOKE_MODEL_CACHE;
  if (cache) fs.cpSync(cache, path.join(workspace, 'models'), { recursive: true });
  console.log(`Smoke test workspace and screenshots: ${run}`);

  const packaged = process.env.LOCALAI_PACKAGED_APP;
  const start = () => electron.launch({
    executablePath: packaged || require('electron'),
    args: packaged ? [] : [desktop],
    env: { ...process.env, LOCALAI_WORKSPACE: workspace, LOCALAI_PROFILE: path.join(run, 'profile') },
  });
  let app;
  try {
    app = await start();
    await app.evaluate(({ dialog }, directory) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [directory] });
    }, folder);
    const page = await app.firstWindow();
    await page.getByText('Local model · qwen2.5:1.5b').waitFor();
    await page.screenshot({ path: path.join(run, 'welcome.png') });
    await page.getByRole('button', { name: 'Local workspace' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('button', { name: 'Add folder', exact: true }).click();
    await dialog.getByRole('button', { name: 'Remove', exact: true }).waitFor();
    await dialog.getByRole('button', { name: 'Index files' }).click();
    await dialog.getByText('Indexing files…').waitFor({ state: 'hidden', timeout: 180000 });
    await dialog.getByText('2 Indexed', { exact: true }).waitFor();
    await dialog.getByRole('button', { name: 'Close', exact: true }).click();

    if (process.argv.includes('--workspace-only')) {
      await page.getByRole('button', { name: 'Model settings' }).click();
      await page.getByLabel('Ollama model').fill('qwen2.5:3b');
      await page.getByLabel('Loopback port').fill('11435');
      await page.getByRole('button', { name: 'Save settings' }).click();
      await page.getByText('Local model · qwen2.5:3b').waitFor();

      await app.close();
      app = await start();
      const restored = await app.firstWindow();
      await restored.getByText('Local model · qwen2.5:3b').waitFor();
      await restored.getByRole('button', { name: 'Model settings' }).click();
      assert.equal(await restored.getByLabel('Loopback port').inputValue(), '11435');
      await restored.getByRole('dialog').getByRole('button', { name: 'Close', exact: true }).click();
      await restored.getByRole('button', { name: 'Local workspace' }).click();
      await restored.getByRole('dialog').getByText('2 Indexed', { exact: true }).waitFor();
      console.log('Folder setup, indexing, and saved model settings passed after restart.');
      return;
    }

    const question = 'What is the Acme travel reimbursement submission deadline, and which portal should I use?';
    await page.getByRole('textbox', { name: 'Ask about your files' }).fill(question);
    await page.getByRole('button', { name: 'Send question' }).click();
    await page.getByText(/14 days/).waitFor({ timeout: 180000 });
    await page.getByText(/Orchid portal/).waitFor();
    const fullWidth = (await page.getByRole('main').boundingBox()).width;
    await page.getByRole('button', { name: /Source \d+: deadline\.txt/ }).click();
    const preview = page.locator('#source-preview');
    await preview.getByRole('heading', { name: 'deadline.txt' }).waitFor();
    await preview.getByText(/submitted within 14 days/).waitFor();
    const chatBounds = await page.getByRole('main').boundingBox();
    const previewBounds = await preview.boundingBox();
    assert.ok(chatBounds.width < fullWidth && previewBounds.x >= chatBounds.x + chatBounds.width);
    assert.equal(await dialog.count(), 0);
    assert.equal(await page.getByRole('textbox', { name: 'Ask about your files' }).isEnabled(), true);
    await page.screenshot({ path: path.join(run, 'split-preview.png') });
    await page.keyboard.press('Escape');
    await preview.waitFor({ state: 'hidden' });
    assert.equal((await page.getByRole('main').boundingBox()).width, fullWidth);
    await page.getByRole('button', { name: /Source \d+: portal\.md/ }).click();
    await preview.locator('.markdown-preview').getByText(/Orchid portal/).waitFor();
    await preview.getByRole('button', { name: 'Close file preview' }).click();

    await app.close();
    app = await start();
    const restored = await app.firstWindow();
    await restored.getByRole('button', { name: /^What is the Acme travel/ }).click();
    await restored.getByText(/Orchid portal/).waitFor();
    assert.equal(await restored.getByText(/14 days/).count(), 1);
    await app.evaluate(({ dialog }, directory) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [directory] });
    }, reference);
    await restored.getByRole('button', { name: 'Local workspace' }).click();
    await restored.getByRole('dialog').getByRole('button', { name: 'Add folder', exact: true }).click();
    await restored.getByRole('dialog').getByText('reference', { exact: true }).waitFor();
    await restored.getByRole('dialog').getByRole('button', { name: 'Close', exact: true }).click();

    // Seed citations to the other registered fixtures so each renderer is exercised independently of model wording.
    await restored.evaluate(async (directory) => {
      const { workspace } = await window.localAI.status();
      const files = [
        ['mileage.pdf', 'page 2'], ['approvals.docx', 'section Travel approval, paragraph 2'],
        ['expense-codes.csv', 'row 2'], ['lodging.xlsx', 'sheet Lodging, row 2'],
      ];
      const sources = files.map(([name, location], index) => ({
        id: index + 1, name, location, path: directory + '/' + name,
      }));
      const thread = { id: 'preview-fixtures', title: 'Preview fixtures', messages: [
        { id: 'preview-answer', role: 'assistant', text: 'Reference files [1] [2] [3] [4].', sources },
      ] };
      const key = 'localai:chats:' + workspace;
      localStorage.setItem(key, JSON.stringify([thread, ...JSON.parse(localStorage.getItem(key) || '[]')]));
    }, reference);
    await restored.reload();
    await restored.getByRole('button', { name: 'Preview fixtures', exact: true }).click();
    const restoredPreview = restored.locator('#source-preview');
    await restored.getByRole('button', { name: 'Source 1: mileage.pdf' }).click();
    await restoredPreview.getByRole('img', { name: 'mileage.pdf, page 2' }).waitFor();
    await restoredPreview.getByRole('button', { name: 'Previous preview page' }).click();
    await restoredPreview.getByRole('img', { name: 'mileage.pdf, page 1' }).waitFor();
    await restored.getByRole('button', { name: 'Source 2: approvals.docx' }).click();
    await restoredPreview.locator('.word-preview').getByText(/Acme travel manager/).waitFor();
    await restored.getByRole('button', { name: 'Source 3: expense-codes.csv' }).click();
    await restoredPreview.getByRole('cell', { name: 'TR-420' }).waitFor();
    await restored.getByRole('button', { name: 'Source 4: lodging.xlsx' }).click();
    await restoredPreview.getByRole('button', { name: 'Lodging', exact: true }).waitFor();
    await restoredPreview.getByRole('cell', { name: '185' }).waitFor();
    console.log('Folder setup, indexing, local chat, all six file previews, split layout, and restored history passed.');
  } finally {
    await app?.close();
  }
}

smoke().catch((error) => { console.error(error); process.exitCode = 1; });
