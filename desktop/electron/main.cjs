const { app, BrowserWindow, dialog, ipcMain, nativeTheme, shell } = require('electron');
const { spawn } = require('node:child_process');
const { existsSync } = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const isMac = process.platform === 'darwin';
const isWindows = process.platform === 'win32';
const defaultWorkspace = path.join(os.homedir(), '.localai');
const workspaceArgument = process.argv.indexOf('--workspace');
const workspace = (workspaceArgument > 0 && process.argv[workspaceArgument + 1]) ||
  process.env.LOCALAI_WORKSPACE || defaultWorkspace;
let mainWindow;
let engineQueue = Promise.resolve();
let activeAsk = null;
let askPending = false;

if (process.env.LOCALAI_PROFILE) {
  app.setPath('userData', path.resolve(process.env.LOCALAI_PROFILE));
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

function runEngine(request) {
  return new Promise((resolve, reject) => {
    const [program, args, sourcePath] = engineCommand();
    const environment = { ...process.env, PYTHONUTF8: '1', HF_HUB_DISABLE_TELEMETRY: '1' };
    if (sourcePath) environment.PYTHONPATH = [sourcePath, process.env.PYTHONPATH].filter(Boolean).join(path.delimiter);
    const child = spawn(program, [...args, '--workspace', workspace], {
      env: environment,
      stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true,
    });
    const asking = request.action === 'ask';
    if (asking) activeAsk = child;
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
    child.once('close', (code, signal) => {
      if (activeAsk === child) activeAsk = null;
      if (tooLarge) return reject(new Error('LocalAI returned an oversized response.'));
      if (signal && asking) return resolve({ cancelled: true });
      if (code !== 0) return reject(new Error(diagnostics.trim() || `The LocalAI engine exited with code ${code}.`));
      let result;
      try { result = JSON.parse(output); }
      catch { return reject(new Error('The LocalAI engine returned an unreadable response.')); }
      if (result.error) return reject(new Error(result.error));
      resolve(result);
    });
    child.stdin.end(JSON.stringify(request));
  });
}

function enqueue(request) {
  const result = engineQueue.then(() => runEngine(request));
  engineQueue = result.catch(() => {});
  return result;
}

function handle(channel, callback) {
  ipcMain.handle(channel, async (event, input) => {
    if (event.sender !== mainWindow?.webContents || event.senderFrame !== mainWindow.webContents.mainFrame) {
      return { error: 'Unexpected desktop window.' };
    }
    try { return { result: await callback(input) }; }
    catch (error) { return { error: error.message || 'The desktop action failed.' }; }
  });
}

function text(value, limit = 2048) {
  if (typeof value !== 'string' || !value.trim() || value.length > limit || value.includes('\0')) {
    throw new Error('Invalid desktop request.');
  }
  return value;
}

handle('workspace:status', () => enqueue({ action: 'status' }));
handle('workspace:index', () => enqueue({ action: 'index' }));
handle('workspace:add', async () => {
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
  if (askPending) throw new Error('Wait for the current answer before asking another question.');
  const request = {
    action: 'ask', question: text(input?.question),
    folder: input?.folder ? text(input.folder, 8192) : null,
    history: Array.isArray(input?.history) ? input.history.slice(-2).map((item) => text(item)) : [],
  };
  askPending = true;
  return enqueue(request).finally(() => { askPending = false; });
});
handle('chat:stop', () => Boolean(activeAsk?.kill()));
handle('source:preview', (input) => runEngine({
  action: 'preview', path: text(input?.path, 8192),
  page: input?.page ?? null, sheet: input?.sheet ? text(input.sheet, 255) : null,
  label: typeof input?.label === 'string' ? input.label.slice(0, 2048) : '',
  coordinates: input?.coordinates ?? {},
}));
handle('source:open', async (input) => {
  const source = await enqueue({ action: 'source', path: text(input, 8192) });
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
  window.on('closed', () => { mainWindow = null; });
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
  app.on('before-quit', () => activeAsk?.kill());
  app.on('window-all-closed', () => { if (!isMac) app.quit(); });
}
