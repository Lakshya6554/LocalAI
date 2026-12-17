const assert = require('node:assert/strict');
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const { _electron: electron } = require('playwright-core');

const desktop = path.resolve(__dirname, '..');
const fixture = path.resolve(desktop, '../tests/fixtures/mvp/travel');
const referenceFixture = path.resolve(desktop, '../tests/fixtures/mvp/reference');

async function freePort() {
  const server = net.createServer();
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  const { port } = server.address();
  await new Promise((resolve, reject) => server.close((error) => error ? reject(error) : resolve()));
  return port;
}

async function smoke() {
  const resume = process.env.LOCALAI_SMOKE_RESUME;
  const run = resume ? path.resolve(resume) : fs.mkdtempSync(path.join(os.tmpdir(), 'localai-desktop-'));
  const workspace = path.join(run, 'workspace');
  const folder = path.join(run, 'travel');
  const reference = path.join(run, 'reference');
  const workspaceOnly = process.argv.includes('--workspace-only');
  const recovery = process.argv.includes('--verify-recovery');
  const setupOnly = process.argv.includes('--setup-only');
  const mockup = process.argv.includes('--mockup');
  const cache = process.env.LOCALAI_SMOKE_MODEL_CACHE;
  if (resume) {
    assert.ok(setupOnly && !recovery && !workspaceOnly && !mockup, 'Resume an interrupted smoke run with --setup-only.');
    assert.ok(fs.existsSync(path.join(workspace, 'config.yaml')) && fs.existsSync(path.join(run, 'ollama-models')),
      'Set LOCALAI_SMOKE_RESUME to the disposable directory from a --verify-recovery run.');
  } else {
    fs.mkdirSync(workspace);
    fs.cpSync(fixture, folder, { recursive: true });
    fs.cpSync(referenceFixture, reference, { recursive: true });
    if (cache && !recovery) fs.cpSync(cache, path.join(workspace, 'models'), { recursive: true });
    if (workspaceOnly) fs.writeFileSync(path.join(workspace, '.desktop-setup-v1'), '1\n');
    if (recovery || mockup) {
      const model = recovery ? '  model: "qwen2.5:1.5b"\n' : '';
      fs.writeFileSync(path.join(workspace, 'config.yaml'), `generation:\n${model}  port: ${await freePort()}\n`);
    }
  }
  console.log(`Smoke test workspace and screenshots: ${run}`);

  const packaged = process.env.LOCALAI_PACKAGED_APP;
  const start = () => electron.launch({
    executablePath: packaged || require('electron'),
    args: packaged ? [] : [desktop],
    env: {
      ...process.env, LOCALAI_WORKSPACE: workspace, LOCALAI_PROFILE: path.join(run, 'profile'),
      ...((recovery || resume) && { OLLAMA_MODELS: path.join(run, 'ollama-models') }),
    },
  });
  let app;
  let page;
  const queueFolder = () => app.evaluate(({ dialog }, directory) => {
    dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [directory] });
  }, folder);
  try {
    app = await start();
    await queueFolder();
    page = await app.firstWindow();
    if (!workspaceOnly) {
      await page.getByRole('heading', { name: 'Set up LocalAI' }).waitFor();
      const open = page.getByRole('button', { name: 'Open workspace' });
      const download = page.getByRole('button', { name: 'Download all and set up' });
      const setupAction = page.locator('.setup-actions button:enabled').filter({ hasText: /^(Open workspace|Download all and set up)$/ });
      await setupAction.waitFor({ timeout: 120000 });
      if (mockup) {
        const screenshot = path.resolve(desktop, '../docs/mockups/localai-first-launch-setup.png');
        await page.screenshot({ path: screenshot });
        await page.setViewportSize({ width: 680, height: 540 });
        const bottom = await page.locator('.setup-footer').evaluate((element) => element.getBoundingClientRect().bottom);
        assert.ok(bottom <= 540, `The setup actions extend below the minimum viewport (${bottom}px).`);
        console.log(`Updated ${screenshot}`);
        return;
      }
      if (recovery) {
        await download.click({ timeout: 120000 });
        const chat = page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'Chat model', exact: true }) });
        await chat.locator('progress[value]:not([value="0"])').waitFor({ timeout: 900000 });
        await page.getByRole('button', { name: 'Cancel', exact: true }).click();
        await page.getByRole('alert').filter({ hasText: 'Setup paused' }).waitFor();
        await chat.getByRole('button', { name: 'Retry', exact: true }).click();
        console.log('Interrupted an active chat model download and retried it.');
      } else if (cache || resume) {
        await page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'Search model' }) })
          .getByText('Ready', { exact: true }).waitFor({ timeout: 120000 });
      }
      if (!recovery) {
        if (!await open.isEnabled()) await download.click({ timeout: 120000 });
      }
      await open.click({ timeout: 900000 });
      await page.getByRole('heading', { name: 'Set up LocalAI' }).waitFor({ state: 'hidden' });
      console.log('First-launch setup passed.');
      if (recovery) {
        // Re-run setup in the disposable workspace to prove the runtime and both models are detected.
        await app.close();
        fs.unlinkSync(path.join(workspace, '.desktop-setup-v1'));
        app = await start();
        await queueFolder();
        page = await app.firstWindow();
        const row = (name) => page.getByRole('listitem').filter({ has: page.getByRole('heading', { name, exact: true }) });
        await row('Search model').getByText('Ready', { exact: true }).waitFor({ timeout: 120000 });
        const runtime = row('Local runtime');
        await runtime.getByText('Ollama detected', { exact: true }).waitFor();
        const startRuntime = runtime.getByRole('button', { name: 'Start', exact: true });
        const detectedRuntime = startRuntime.or(runtime.getByText('Ready', { exact: true }));
        await detectedRuntime.waitFor();
        if (await startRuntime.isVisible()) await startRuntime.click();
        await row('Chat model').getByText('Ready', { exact: true }).waitFor({ timeout: 120000 });
        await page.getByRole('button', { name: 'Open workspace' }).click();
        await page.getByRole('heading', { name: 'Set up LocalAI' }).waitFor({ state: 'hidden' });
        console.log('Detected the existing runtime and verified both cached models.');
      }
      if (setupOnly) {
        await app.close();
        app = await start();
        await (await app.firstWindow()).getByRole('button', { name: 'Local workspace' }).waitFor();
        console.log('The workspace reopened without the checklist.');
        return;
      }
    }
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

    if (workspaceOnly) {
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

    const policies = path.join(run, 'policies');
    fs.mkdirSync(policies);
    const portal = 'portal.md';
    fs.renameSync(path.join(folder, portal), path.join(policies, portal));
    fs.copyFileSync(path.resolve(desktop, '../tests/fixtures/mvp/failure/malformed.csv'), path.join(reference, 'malformed.csv'));
    await app.evaluate(({ dialog }, directories) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [directories.shift()] });
    }, [policies, reference]);
    await page.getByRole('button', { name: 'Local workspace' }).click();
    await dialog.getByRole('button', { name: 'Add folder', exact: true }).click();
    await dialog.getByText('policies', { exact: true }).waitFor();
    await dialog.getByRole('button', { name: 'Add folder', exact: true }).click();
    await dialog.getByText('reference', { exact: true }).waitFor();
    await dialog.getByText('Select Index files to process files waiting to be indexed.').waitFor();
    await dialog.getByRole('button', { name: 'Index files' }).click();
    await dialog.getByText('1 Failed', { exact: true }).waitFor({ timeout: 180000 });
    await dialog.getByText(/Failed job .*malformed\.csv/).waitFor();
    await dialog.getByText('Check the affected files above, then select Index files to retry.').waitFor();
    await dialog.getByText('6 Indexed', { exact: true }).waitFor();
    await dialog.getByRole('button', { name: 'Close', exact: true }).click();

    await page.getByRole('button', { name: 'Search scope: All folders' }).press('Enter');
    const scope = page.getByRole('dialog', { name: 'Search scope' });
    await scope.getByRole('checkbox', { name: /^travel / }).press('Space');
    await scope.getByRole('checkbox', { name: /^policies / }).check();
    assert.equal(await scope.getByRole('checkbox', { name: /^reference / }).isChecked(), false);
    await scope.getByRole('button', { name: 'Apply scope' }).click();
    await page.getByRole('button', { name: 'Search scope: 2 folders' }).waitFor();
    const firstLine = 'What is the Acme travel reimbursement submission deadline,';
    const composer = page.getByRole('textbox', { name: 'Ask about your files' });
    const stop = page.getByRole('button', { name: 'Stop response' });
    const retry = page.getByRole('button', { name: 'Retry', exact: true });
    await composer.fill(firstLine);
    await composer.press('Shift+Enter');
    await composer.press('End');
    await composer.pressSequentially('and which portal should I use?');
    assert.equal(await composer.inputValue(), `${firstLine}\nand which portal should I use?`);
    await composer.press('Enter');
    await stop.press('Space');
    await page.getByText('Response stopped.', { exact: true }).waitFor();
    await retry.press('Enter');
    await page.locator('.partial-answer').waitFor({ timeout: 180000 });
    await stop.press('Space');
    await page.getByText('Response stopped.', { exact: true }).waitFor();
    await retry.press('Enter');
    await page.locator('.partial-answer').waitFor({ timeout: 180000 });
    await stop.waitFor({ state: 'hidden' });
    await page.getByText(/14 days/).waitFor({ timeout: 180000 });
    await page.getByText(/Orchid portal/).waitFor();
    assert.equal(await page.getByRole('log').getByText(firstLine, { exact: false }).count(), 1);
    await page.keyboard.press(process.platform === 'darwin' ? 'Meta+k' : 'Control+k');
    assert.equal(await page.getByRole('textbox', { name: 'Search chats' }).evaluate((element) => document.activeElement === element), true);
    const fullWidth = (await page.getByRole('main').boundingBox()).width;
    await page.getByRole('button', { name: /Source \d+: deadline\.txt/ }).click();
    const preview = page.locator('#source-preview');
    await preview.getByRole('heading', { name: 'deadline.txt' }).waitFor();
    await preview.getByText(/submitted within 14 days/).waitFor();
    await app.evaluate(({ shell }) => {
      globalThis.localAISmokeOriginal = new Promise((resolve) => {
        shell.openPath = async (file) => { resolve(file); return ''; };
      });
    });
    await preview.getByRole('button', { name: 'Open original file' }).click();
    const opened = await app.evaluate(() => Promise.race([
      globalThis.localAISmokeOriginal, new Promise((resolve) => setTimeout(resolve, 15000)),
    ]));
    assert.ok(opened, 'Open original file should hand Electron a path.');
    assert.equal(fs.realpathSync.native(opened), fs.realpathSync.native(path.join(folder, 'deadline.txt')));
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
    await preview.getByRole('button', { name: 'Use in chat', exact: true }).click();
    await preview.getByRole('button', { name: 'Close file preview' }).click();
    const namedQuestion = 'What is the submission deadline in deadline.txt?';
    await composer.fill(namedQuestion);
    await composer.press('Enter');
    await stop.waitFor();
    await stop.waitFor({ state: 'hidden', timeout: 180000 });
    await page.getByRole('article', { name: 'LocalAI answer' }).last().getByRole('button', { name: /Source \d+: deadline\.txt/ }).waitFor();

    await app.close();
    app = await start();
    const restored = await app.firstWindow();
    page = restored;
    await restored.getByRole('button', { name: /^What is the Acme travel/ }).click();
    await restored.getByText(/Orchid portal/).waitFor();
    await restored.getByRole('article', { name: 'LocalAI answer' }).last().getByText(/14 days/).waitFor();
    await restored.getByRole('button', { name: 'Search scope: 2 folders' }).click();
    assert.equal(await restored.getByRole('checkbox', { name: /^travel / }).isChecked(), true);
    assert.equal(await restored.getByRole('checkbox', { name: /^policies / }).isChecked(), true);
    assert.equal(await restored.getByRole('checkbox', { name: /^reference / }).isChecked(), false);
    await restored.getByRole('dialog').getByRole('button', { name: 'Close', exact: true }).click();
    await restored.getByRole('button', { name: 'Remove portal.md from chat' }).click();
    fs.writeFileSync(path.join(folder, 'deadline.txt'), 'Acme employee travel reimbursement requests must be submitted within 21 days.\n');
    await restored.getByRole('button', { name: 'Local workspace' }).click();
    const workspaceDialog = restored.getByRole('dialog', { name: 'Workspace' });
    await workspaceDialog.getByRole('button', { name: 'Index files' }).click();
    await workspaceDialog.getByText('Indexing files…').waitFor();
    await workspaceDialog.getByText('Indexing files…').waitFor({ state: 'hidden', timeout: 180000 });
    await workspaceDialog.getByText('6 Indexed', { exact: true }).waitFor();
    await workspaceDialog.getByRole('button', { name: 'Close', exact: true }).click();
    const followUp = 'What is the submission deadline in that file?';
    const restoredComposer = restored.getByRole('textbox', { name: 'Ask about your files' });
    await restoredComposer.fill(followUp);
    await restoredComposer.press('Enter');
    const restoredStop = restored.getByRole('button', { name: 'Stop response' });
    await restoredStop.waitFor();
    await restoredStop.waitFor({ state: 'hidden', timeout: 180000 });
    const latestAnswer = restored.getByRole('article', { name: 'LocalAI answer' }).last();
    await latestAnswer.getByText(/21 days/).waitFor();
    await latestAnswer.getByRole('button', { name: /Source \d+: deadline\.txt/ }).waitFor();
    await restored.getByRole('button', { name: 'New chat' }).click();
    await restoredComposer.fill(followUp);
    await restoredComposer.press('Enter');
    await latestAnswer.getByText(/Which file do you mean/).waitFor();
    assert.equal(await latestAnswer.getByRole('button', { name: /^Source / }).count(), 0);
    await restored.getByRole('button', { name: 'New chat' }).click();
    await restored.getByRole('button', { name: 'Search scope: All folders' }).waitFor();
    await restored.getByRole('button', { name: 'Model settings', exact: true }).click();
    await restored.getByLabel('Ollama model').fill('localai-smoke-missing:latest');
    await restored.getByRole('button', { name: 'Save settings' }).click();
    await restored.getByText('Local model · localai-smoke-missing:latest').waitFor();
    await restoredComposer.fill(namedQuestion);
    await restoredComposer.press('Enter');
    await restored.getByText(/Run ollama pull localai-smoke-missing:latest/).waitFor({ timeout: 180000 });
    await restored.getByRole('button', { name: 'Open model settings' }).click();
    await restored.getByLabel('Ollama model').fill('qwen2.5:1.5b');
    await restored.getByRole('button', { name: 'Save settings' }).click();
    await restored.getByText('Local model · qwen2.5:1.5b').waitFor();
    await restored.getByRole('button', { name: 'Retry', exact: true }).click();
    await restored.getByRole('button', { name: 'Stop response' }).waitFor({ state: 'hidden', timeout: 180000 });
    await restored.getByRole('button', { name: /Source \d+: deadline\.txt/ }).waitFor();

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
    console.log('Folder setup, indexing, chat controls, folder scope, six file previews, original-file handoff, model recovery, selected files, a fresh citation follow-up after restart, and new-chat isolation passed.');
  } catch (error) {
    if (page && !page.isClosed()) {
      const alerts = await page.getByRole('alert').allTextContents().catch(() => []);
      if (alerts.length) console.error('App alerts:', alerts.join('\n'));
      await page.screenshot({ path: path.join(run, 'failure.png'), timeout: 5000 }).catch(() => {});
    }
    throw error;
  } finally {
    await app?.close();
  }
}

smoke().catch((error) => { console.error(error); process.exitCode = 1; });
