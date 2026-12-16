const { spawnSync } = require('node:child_process');
const { existsSync, mkdirSync } = require('node:fs');
const path = require('node:path');

const desktop = path.resolve(__dirname, '..');
const root = path.dirname(desktop);
const windows = process.platform === 'win32';
const virtualPython = path.join(root, '.venv', windows ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.LOCALAI_PYTHON || (existsSync(virtualPython) ? virtualPython : windows ? 'python' : 'python3');
const build = path.join(desktop, 'build');
mkdirSync(build, { recursive: true });

const result = spawnSync(python, [
  '-m', 'PyInstaller', '--noconfirm', '--onedir', '--name', 'localai-engine',
  '--distpath', path.join(build, 'backend'), '--workpath', path.join(build, 'pyinstaller'),
  '--specpath', build, '--paths', path.join(root, 'src'),
  '--collect-data', 'sentence_transformers', '--collect-data', 'transformers', '--collect-data', 'kernels',
  '--collect-submodules', 'transformers.models.bert',
  '--recursive-copy-metadata', 'sentence-transformers',
  '--exclude-module', 'PySide6', '--exclude-module', 'matplotlib',
  path.join(__dirname, 'engine-entry.py'),
], {
  cwd: root, stdio: 'inherit',
  env: { ...process.env, PYINSTALLER_CONFIG_DIR: process.env.PYINSTALLER_CONFIG_DIR || path.join(build, 'cache') },
});

if (result.error) throw result.error;
process.exit(result.status ?? 1);
