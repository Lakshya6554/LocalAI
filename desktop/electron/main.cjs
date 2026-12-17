const { app, BrowserWindow, dialog, ipcMain, nativeTheme, shell } = require('electron');
const { spawn } = require('node:child_process');
const { randomUUID } = require('node:crypto');
const { existsSync } = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const DesktopSetup = require('./setup.cjs');

const isMac = process.platform === 'darwin';
const isWindows = process.platform === 'win32';
const defaultWorkspace = path.join(os.homedir(), '.localai');
const workspaceArgument = process.argv.indexOf('--workspace');
const workspace = path.resolve((workspaceArgument > 0 && process.argv[workspaceArgument + 1]) ||
  process.env.LOCALAI_WORKSPACE || defaultWorkspace);
const backend = backendOrigin(process.env.LOCALAI_BACKEND_URL);
const setup = backend ? null : new DesktopSetup(workspace, (request, signal) => runEngine(request, null, signal));
let mainWindow;
let engineQueue = Promise.resolve();
let activeAsk = null;

if (process.env.LOCALAI_PROFILE) {
  app.setPath('userData', path.resolve(process.env.LOCALAI_PROFILE));
}

function backendOrigin(value) {
  if (!value) return null;
  const url = new URL(value);
  if (url.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) ||
      url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new Error('LOCALAI_BACKEND_URL must be a loopback HTTP origin, such as http://127.0.0.1:8765.');
  }
  return url.origin;
}

function engineResult(result) {
  if (result.error) {
    const error = new Error(result.error);
    error.action = result.errorAction;
    throw error;
  }
  return result;
}

async function remoteEngine(request, ask) {
  if (ask?.cancelled) return { cancelled: true };
  if (ask) ask.remoteId = randomUUID();
  let response;
  try {
    response = await fetch(`${backend}/api/engine`, {
      method: 'POST', redirect: 'error',
      headers: { 'Content-Type': 'application/json', 'X-LocalAI-Client': '1' },
      body: JSON.stringify(ask ? { ...request, id: ask.remoteId } : request),
    });
  } catch {
    throw new Error(`Could not reach LocalAI at ${backend}. Start the Compose stack and try again.`);
  }
  const result = engineResult(await response.json());
  if (result.workspace) result.workspace = `${backend}${result.workspace}`;
  return ask?.cancelled ? { cancelled: true } : result;
}

function engineCommand() {
  if (app.isPackaged) {
    return [path.join(process.resourcesPath, 'engine', isWindows ? 'localai-engine.exe' : 'localai-engine'), []];
  }
  const project = path.resolve(__dirname, '..', '..');
  const localPython = path.join(project, '.venv', isWindows ? 'Scripts/python.exe' : 'bin/python');
  const python = process.env.LOCALAI_PYTHON || (existsSync(localPython) ? localPython : isWindows ? 'python' : 'python3');
  return [python, ['-m', 'localai.desktop'], path.join(project, 'src')];
}

function runEngine(request, ask, signal) {
  if (backend) return remoteEngine(request, ask);
  return new Promise((resolve, reject) => {
    if (ask?.cancelled) return resolve({ cancelled: true });
    const [program, args, sourcePath] = engineCommand();
    const environment = { ...process.env, PYTHONUTF8: '1', HF_HUB_DISABLE_TELEMETRY: '1' };
    if (request.action === 'setup-search') environment.HF_HUB_DISABLE_XET = '1';
    if (sourcePath) environment.PYTHONPATH = [sourcePath, process.env.PYTHONPATH].filter(Boolean).join(path.delimiter);
    const child = spawn(program, [...args, '--workspace', workspace], {
      env: environment,
      stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true, signal,
    });
    if (ask) ask.child = child;
    let output = '';
    let diagnostics = '';
    let tooLarge = false;
    child.stdout.setEncoding('utf8').on('data', (chunk) => {
      if (tooLarge) return;
      output += chunk;
      if (output.length > 4 * 1024 * 1024) {
        tooLarge = true;
        child.kill();
      }
    });
    child.stderr.setEncoding('utf8').on('data', (chunk) => {
      diagnostics = (diagnostics + chunk).slice(-1700);
    });
    child.stdin.on('error', () => {});
    child.once('error', (error) => reject(new Error(`Could not start the LocalAI engine. ${error.message}`)));
    child.once('close', (code) => {
      if (ask) ask.child = null;
      if (ask?.cancelled) return resolve({ cancelled: true });
      if (tooLarge) return reject(new Error('LocalAI returned an oversized response.'));
      if (code !== 0) return reject(new Error(diagnostics.trim() || `The LocalAI engine exited with code ${code}.`));
      let result;
      try { result = JSON.parse(output); }
      catch { return reject(new Error('The LocalAI engine returned an unreadable response.')); }
      try { resolve(engineResult(result)); }
      catch (error) { reject(error); }
    });
    child.stdin.end(JSON.stringify(request));
  });
}

function enqueue(request, ask) {
  const result = engineQueue.then(() => runEngine(request, ask));
  engineQueue = result.catch(() => {});
  return result;
}

function handle(channel, callback) {
  ipcMain.handle(channel, async (event, input) => {
    if (event.sender !== mainWindow?.webContents || event.senderFrame !== mainWindow.webContents.mainFrame) {
      return { error: 'Unexpected desktop window.' };
    }
    try { return { result: await callback(input) }; }
    catch (error) { return { error: error.message || 'The desktop action failed.', action: error.action }; }
  });
}

function text(value, limit = 2048) {
  if (typeof value !== 'string' || !value.trim() || value.length > limit || value.includes('\0')) {
    throw new Error('Invalid desktop request.');
  }
  return value;
}

handle('workspace:status', () => enqueue({ action: 'status' }));
handle('setup:status', () => setup?.open() ?? { complete: true });
handle('setup:run', (action) => setup?.run(action) ?? { complete: true });
handle('setup:cancel', () => setup?.cancel() ?? { complete: true });
handle('workspace:index', () => enqueue({ action: 'index' }));
handle('workspace:add', async (input) => {
  if (backend) return enqueue({ action: 'register', path: text(input, 8192) });
  const selected = await dialog.showOpenDialog(mainWindow, {
    title: 'Add a folder to LocalAI', properties: ['openDirectory'],
  });
  if (selected.canceled) return null;
  return enqueue({ action: 'register', path: selected.filePaths[0] });
});
handle('workspace:remove', async (input) => {
  const folder = text(input, 8192);
  const { response } = await dialog.showMessageBox(mainWindow, {
    type: 'warning', message: 'Remove this folder from LocalAI?',
    detail: `${folder}\n\nYour files will stay in the original folder.`,
    buttons: ['Cancel', 'Remove folder'], defaultId: 0, cancelId: 0,
  });
  if (response !== 1) return null;
  return enqueue({ action: 'remove', path: folder });
});
handle('workspace:settings', (input) => {
  const port = input?.port;
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Enter a port from 1 to 65535.');
  return enqueue({ action: 'settings', model: text(input?.model, 160), port });
});
handle('chat:ask', (input) => {
  if (activeAsk) throw new Error('Wait for the current answer before asking another question.');
  if (input?.folders !== undefined && !Array.isArray(input.folders)) throw new Error('Invalid search folders.');
  const context = input?.context;
  if (context !== undefined && (!context || typeof context !== 'object' || Array.isArray(context) ||
      Buffer.byteLength(JSON.stringify(context)) > 300 * 1024)) throw new Error('Invalid conversation context.');
  const request = {
    action: 'ask', question: text(input?.question),
    folders: input?.folders?.map((folder) => text(folder, 8192)) ?? (input?.folder ? [text(input.folder, 8192)] : []),
    history: Array.isArray(input?.history) ? input.history.slice(-2).map((item) => text(item)) : [],
    context,
  };
  const ask = { cancelled: false, child: null };
  activeAsk = ask;
  return enqueue(request, ask).finally(() => { activeAsk = null; });
});
async function stopAsk() {
  if (!activeAsk) return false;
  activeAsk.cancelled = true;
  activeAsk.child?.kill();
  if (activeAsk.remoteId) await remoteEngine({ action: 'stop', id: activeAsk.remoteId });
  return true;
}

handle('chat:stop', stopAsk);
handle('source:preview', (input) => runEngine({
  action: 'preview', path: text(input?.path, 8192),
  page: input?.page ?? null, sheet: input?.sheet ? text(input.sheet, 255) : null,
  label: typeof input?.label === 'string' ? input.label.slice(0, 2048) : '',
  coordinates: input?.coordinates ?? {},
}));
handle('source:open', async (input) => {
  const source = await enqueue({ action: 'source', path: text(input, 8192) });
  if (backend) {
    await shell.openExternal(`${backend}/api/source?${new URLSearchParams({ path: source.path })}`);
    return;
  }
  const error = await shell.openPath(source.path);
  if (error) throw new Error(error);
});

function createWindow() {
  const window = new BrowserWindow({
    width: 1240, height: 820, minWidth: 680, minHeight: 540,
    title: 'LocalAI', backgroundColor: '#fcfbf8',
    ...(isMac ? { titleBarStyle: 'hiddenInset', trafficLightPosition: { x: 16, y: 19 } } : {}),
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      sandbox: true, contextIsolation: true, nodeIntegration: false,
    },
  });
  mainWindow = window;
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  window.webContents.on('will-navigate', (event) => event.preventDefault());
  window.webContents.session.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  window.on('closed', () => { stopAsk().catch(() => {}); mainWindow = null; });
  window.loadFile(path.join(__dirname, '..', 'dist', 'index.html'));
}

function showMainWindow() {
  if (!mainWindow || mainWindow.isDestroyed()) {
    createWindow();
    return;
  }
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  nativeTheme.themeSource = 'light';
  app.whenReady().then(showMainWindow);
  app.on('activate', () => { if (app.isReady()) showMainWindow(); });
  app.on('second-instance', () => { if (app.isReady()) showMainWindow(); });
  app.on('before-quit', () => {
    setup?.stop();
    stopAsk().catch(() => {});
  });
  app.on('window-all-closed', () => { if (!isMac) app.quit(); });
}
