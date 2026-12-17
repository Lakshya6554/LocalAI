const { spawn } = require('node:child_process');
const { createHash } = require('node:crypto');
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { Transform } = require('node:stream');
const { pipeline } = require('node:stream/promises');
const { createZstdDecompress } = require('node:zlib');
const { setTimeout: delay } = require('node:timers/promises');

const version = 'v0.40.22';
const windows = process.platform === 'win32';
const executable = windows ? 'ollama.exe' : 'ollama';
// Official release archives and SHA-256 digests.
const assets = {
  'darwin-arm64': ['ollama-darwin.tgz', 193_525_367, '52d17a0e4611b998c30aab437361a93503e0a9d0c9dc89e8f7eec21794aaa042'],
  'linux-x64': ['ollama-linux-amd64.tar.zst', 1_650_000_000, '6145ff43ff5238ad5ff4ddec271f45ab87e6f068dd6be8c288b95417e78c4bc2'],
  'linux-arm64': ['ollama-linux-arm64.tar.zst', 1_700_000_000, '4bb660af9bfc4314f88ee6645860b95c261be56a1c8eaf1614cc97330dbaad1a'],
  'win32-x64': ['ollama-windows-amd64.zip', 1_750_000_000, '8c07d3b7cdc20d8d5a5e129b44f2001e1bd55a06623c448ddcfa91673103f0a8'],
  'win32-arm64': ['ollama-windows-arm64.zip', 470_000_000, '5365065ba4c90299453726ad209fbe018afca1f135e120ba0b2a3461e11797b7'],
};
const asset = assets[`${process.platform}-${process.arch}`];

function executableAt(directories) {
  return directories.filter(Boolean).filter((directory) => path.isAbsolute(directory)).map((directory) => {
    return path.join(directory, executable);
  }).find((file) => {
    try { fs.accessSync(file, fs.constants.X_OK); return fs.statSync(file).isFile(); }
    catch { return false; }
  });
}

async function extract(file, directory, signal) {
  const zstd = asset[0].endsWith('.zst');
  const tar = windows ? path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'tar.exe') : '/usr/bin/tar';
  const child = spawn(tar, ['-xf', zstd ? '-' : file, '-C', directory], {
    windowsHide: true, signal, stdio: [zstd ? 'pipe' : 'ignore', 'ignore', 'pipe'],
  });
  let diagnostic = '';
  child.stderr.setEncoding('utf8').on('data', (text) => { diagnostic = (diagnostic + text).slice(-1000); });
  const done = new Promise((resolve, reject) => {
    child.once('error', reject);
    child.once('close', (code) => code === 0 ? resolve() : reject(new Error(diagnostic.trim() || 'Could not unpack Ollama.')));
  });
  if (zstd) await Promise.all([done, pipeline(fs.createReadStream(file), createZstdDecompress(), child.stdin, { signal })]);
  else await done;
}

class OllamaRuntime {
  constructor(workspace) {
    // Keep each release separate so an interrupted upgrade cannot damage an existing install.
    this.directory = path.join(workspace, 'runtime', version);
    this.modelsDirectory = path.resolve(process.env.OLLAMA_MODELS || path.join(os.homedir(), '.ollama', 'models'));
    this.downloadSize = asset?.[1];
  }

  executable() {
    return executableAt([
      this.directory, path.join(this.directory, 'bin'),
      ...(process.env.PATH || '').split(path.delimiter),
      '/opt/homebrew/bin', '/usr/local/bin', '/usr/bin',
      '/Applications/Ollama.app/Contents/Resources', path.join(os.homedir(), 'Applications/Ollama.app/Contents/Resources'),
      process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, 'Programs', 'Ollama'),
    ]);
  }

  async install(report, signal) {
    if (!asset) throw new Error('Automatic Ollama installation is unavailable for this device. Install Ollama and select Check again.');
    const [name, bytes, digest] = asset;
    const parent = path.dirname(this.directory);
    await fsp.mkdir(parent, { recursive: true });
    const staging = await fsp.mkdtemp(path.join(parent, 'install-'));
    const file = path.join(staging, name);
    const unpacked = path.join(staging, 'unpacked');
    try {
      const response = await fetch(`https://github.com/ollama/ollama/releases/download/${version}/${name}`, { signal });
      if (!response.ok || !response.body) throw new Error(`Ollama download returned HTTP ${response.status}.`);
      const total = Number(response.headers.get('content-length')) || bytes;
      const hash = createHash('sha256');
      let received = 0;
      const meter = new Transform({
        transform(chunk, _encoding, callback) {
          received += chunk.length;
          if (received > total * 1.1 || received > bytes * 1.1) return callback(new Error('The Ollama download exceeded its expected size.'));
          hash.update(chunk);
          report('Downloading Ollama…', received / total);
          callback(null, chunk);
        },
      });
      await pipeline(response.body, meter, fs.createWriteStream(file), { signal });
      if (hash.digest('hex') !== digest) throw new Error('The Ollama download failed checksum verification. Retry the download.');
      report('Installing Ollama…');
      await fsp.mkdir(unpacked);
      await extract(file, unpacked, signal);
      if (!executableAt([unpacked, path.join(unpacked, 'bin')])) throw new Error('The Ollama archive did not contain the expected executable.');
      signal.throwIfAborted();
      try { await fsp.rename(unpacked, this.directory); }
      catch (error) {
        if (!executableAt([this.directory, path.join(this.directory, 'bin')])) throw error;
      }
    } finally {
      await fsp.rm(staging, { recursive: true, force: true });
    }
  }

  async request(port, route, { payload, signal, timeout = 3000 } = {}) {
    const response = await fetch(`http://127.0.0.1:${port}/api/${route}`, {
      redirect: 'error',
      signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(timeout)]) : AbortSignal.timeout(timeout),
      ...(payload && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }),
    });
    if (!response.ok) {
      await response.body?.cancel();
      throw new Error(`Ollama returned HTTP ${response.status} for ${route}.`);
    }
    return response;
  }

  async models(port, signal) {
    try {
      const body = await (await this.request(port, 'tags', { signal })).json();
      return Array.isArray(body.models) ? body.models : null;
    } catch (error) {
      signal?.throwIfAborted();
      return null;
    }
  }

  async start(port, signal) {
    const running = await this.models(port, signal);
    if (running) return running;
    const program = this.executable();
    if (!program) throw new Error('Ollama is missing. Install the local runtime first.');
    if (this.child && this.port !== port) this.stop();
    if (!this.child) {
      const child = spawn(program, ['serve'], {
        windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'],
        env: { ...process.env, OLLAMA_HOST: `127.0.0.1:${port}`, OLLAMA_NO_CLOUD: '1', OLLAMA_MODELS: this.modelsDirectory },
      });
      this.child = child;
      this.port = port;
      this.diagnostic = '';
      child.stderr.setEncoding('utf8').on('data', (data) => {
        if (this.child === child) this.diagnostic = (this.diagnostic + data).slice(-1200);
      });
      child.once('error', (error) => {
        if (this.child === child) this.diagnostic = error.message;
      });
      child.once('close', () => { if (this.child === child) this.child = null; });
    }
    const deadline = Date.now() + 25000;
    while (this.child && Date.now() < deadline) {
      const models = await this.models(port, signal);
      if (models) return models;
      await delay(350, undefined, { signal });
    }
    this.stop();
    throw new Error(`Ollama could not start on port ${port}. ${this.diagnostic.trim().split('\n').at(-1)}`.trim());
  }

  stop() {
    this.child?.kill();
    this.child = null;
  }
}

module.exports = OllamaRuntime;
