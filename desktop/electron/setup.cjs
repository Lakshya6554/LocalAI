const { randomUUID } = require('node:crypto');
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const OllamaRuntime = require('./ollama-runtime.cjs');

const GiB = 1024 ** 3;
const MB = 1000 ** 2;
const standard = 'qwen2.5:1.5b';
const compact = 'qwen2.5:0.5b';
const chatSizes = { [standard]: 986 * MB, [compact]: 398 * MB };

function storage(directory) {
  for (;;) {
    try {
      const disk = fs.statfsSync(directory);
      return disk.bavail * disk.bsize;
    } catch (error) {
      const parent = path.dirname(directory);
      if (error.code !== 'ENOENT' || parent === directory) throw error;
      directory = parent;
    }
  }
}

function requireSpace(directory, bytes) {
  if (storage(directory) < bytes) throw new Error('Free up storage for this download, then retry.');
}

function localModel(models, name) {
  return models?.some((model) => model.name === name && !model.remote_host && !model.remote_model);
}

async function* pullUpdates(body) {
  const decoder = new TextDecoder();
  let pending = '';
  for await (const chunk of body) {
    pending += decoder.decode(chunk, { stream: true });
    const lines = pending.split('\n');
    pending = lines.pop();
    for (const line of lines) {
      if (line.trim()) yield JSON.parse(line);
    }
    if (pending.length > 1024 * 1024) throw new Error('Ollama returned an oversized download update.');
  }
  pending += decoder.decode();
  if (pending.trim()) yield JSON.parse(pending);
}

function downloadProgress(directory, total) {
  if (!total || !fs.existsSync(directory)) return undefined;
  let downloaded = 0;
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    if (!entry.isFile()) continue;
    try { downloaded += fs.statSync(path.join(directory, entry.name)).size; }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
  }
  return Math.min(.99, downloaded / total);
}

class DesktopSetup {
  constructor(workspace, engine) {
    this.workspace = workspace;
    this.engine = engine;
    this.runtime = new OllamaRuntime(workspace);
    this.marker = path.join(workspace, '.desktop-setup-v1');
    this.complete = fs.existsSync(this.marker);
  }

  open() {
    if (this.complete) {
      if (!this.resuming) {
        this.resuming = this.engine({ action: 'setup-info' }).then(({ provider }) => {
          if (this.runtime.executable()) return this.runtime.start(provider.port);
        }).catch(() => {});
      }
    } else if (!this.started) {
      this.started = true;
      this.run('check');
    }
    return this.state();
  }

  state() {
    if (this.complete) return { complete: true };
    const memory = os.totalmem();
    const info = this.info;
    const searchSize = info?.defaultSearch ? 92 * MB : undefined;
    const progress = this.progress?.stage === 'search' && this.progress.label === 'Downloading search model…'
      ? { ...this.progress, fraction: downloadProgress(info.searchBlobs, searchSize) } : this.progress;
    return {
      device: {
        memory, architecture: process.platform === 'darwin' && process.arch === 'arm64' ? 'Apple Silicon' : process.arch,
        free: info && storage(this.workspace),
        chatFree: info && storage(this.runtime.modelsDirectory),
      },
      runtime: {
        ready: this.models != null, installed: Boolean(this.runtime.executable()),
        size: this.runtime.downloadSize,
      },
      search: { model: info?.defaultSearch ? 'all-MiniLM-L6-v2' : info?.searchModel, size: searchSize, ready: Boolean(this.searchReady) },
      chat: {
        model: this.chatModel, size: chatSizes[this.chatModel], ready: Boolean(this.chatReady),
        installed: localModel(this.models, this.chatModel), recommended: info && !info.customChat,
      },
      checked: this.checked,
      busy: Boolean(this.operation),
      progress,
      error: this.error,
      ready: Boolean(this.models && this.searchReady && this.chatReady),
    };
  }

  report(stage, label, fraction) {
    this.progress = { stage, label, fraction };
  }

  run(action) {
    if (!['check', 'runtime', 'search', 'chat', 'all', 'finish'].includes(action)) throw new Error('Unknown setup action.');
    if (this.complete || this.operation) return this.state();
    const controller = new AbortController();
    this.operation = controller;
    this.error = null;
    this.perform(action, controller.signal).catch((error) => {
      if (controller.signal.aborted) {
        this.error = { stage: this.progress?.stage, message: 'Setup paused. Retry to continue.' };
      } else {
        this.error = { stage: this.progress?.stage, message: error.message };
      }
    }).finally(() => {
      this.checked = Boolean(this.info);
      this.progress = null;
      this.operation = null;
    });
    return this.state();
  }

  cancel() {
    this.operation?.abort();
    return this.state();
  }

  async inspect(signal) {
    this.report('check', 'Checking device and models…');
    this.info = await this.engine({ action: 'setup-info' }, signal);
    const { provider, searchCached } = this.info;
    this.models = await this.runtime.models(provider.port, signal);
    this.selectChatModel();
    this.searchReady = false;
    this.chatReady = false;
    if (searchCached) {
      try { await this.prepareSearch(signal, true); }
      catch (error) {
        signal.throwIfAborted();
        this.error = { stage: 'search', message: error.message };
      }
    }
    if (localModel(this.models, this.chatModel)) await this.verifyChat(signal);
  }

  selectChatModel() {
    const { provider, customChat } = this.info;
    const previous = this.chatModel;
    this.chatModel = provider.model;
    if (!customChat && !localModel(this.models, provider.model)) {
      const smaller = os.totalmem() < 8 * GiB || storage(this.runtime.modelsDirectory) < 1100 * MB;
      if (localModel(this.models, compact) || smaller) this.chatModel = compact;
    }
    if (previous !== this.chatModel) this.chatReady = false;
  }

  async prepareSearch(signal, localOnly = false) {
    this.searchReady = false;
    if (!localOnly) requireSpace(this.workspace, (this.info.defaultSearch ? 92 : 256) * MB);
    this.report('search', localOnly ? 'Checking search model…' : 'Downloading search model…');
    await this.engine({ action: 'setup-search', localOnly }, signal);
    this.searchReady = true;
  }

  async prepareRuntime(signal) {
    const port = this.info.provider.port;
    this.models = await this.runtime.models(port, signal);
    if (this.models) {
      this.selectChatModel();
      return;
    }
    if (!this.runtime.executable()) {
      this.report('runtime', 'Preparing Ollama download…');
      if (this.runtime.downloadSize) requireSpace(this.workspace, this.runtime.downloadSize * 3);
      await this.runtime.install((label, fraction) => this.report('runtime', label, fraction), signal);
    }
    this.report('runtime', 'Starting Ollama…');
    this.models = await this.runtime.start(port, signal);
    this.selectChatModel();
  }

  async prepareChat(signal) {
    this.chatReady = false;
    if (!localModel(this.models, this.chatModel)) {
      if (this.models?.some((model) => model.name === this.chatModel)) {
        throw new Error('The configured chat model points to a cloud model. Choose a local Ollama model in the workspace configuration.');
      }
      if (this.runtime.child) requireSpace(this.runtime.modelsDirectory, chatSizes[this.chatModel] ?? 256 * MB);
      this.report('chat', 'Starting chat model download…');
      const response = await this.runtime.request(this.info.provider.port, 'pull', {
        payload: { model: this.chatModel, stream: true }, signal, timeout: 60 * 60 * 1000,
      });
      const layers = new Map();
      let success = false;
      for await (const update of pullUpdates(response.body)) {
        if (update.error) throw new Error(update.error);
        if (update.status === 'success') success = true;
        if (update.digest && update.total) {
          layers.set(update.digest, { completed: update.completed ?? 0, total: update.total });
        }
        const totals = [...layers.values()].reduce(([received, total], layer) =>
          [received + layer.completed, total + layer.total], [0, 0]);
        this.report('chat', update.digest ? 'Downloading chat model…' : 'Preparing chat model…',
          update.digest && totals[1] ? Math.min(.99, totals[0] / totals[1]) : undefined);
      }
      if (!success) throw new Error('The chat download ended early. Retry to continue.');
      this.models = await this.runtime.models(this.info.provider.port, signal);
    }
    await this.verifyChat(signal);
  }

  async verifyChat(signal) {
    this.chatReady = false;
    if (!localModel(this.models, this.chatModel)) throw new Error('Ollama did not report the local chat model. Retry setup.');
    this.report('chat', 'Checking chat model…');
    const response = await this.runtime.request(this.info.provider.port, 'chat', {
      payload: { model: this.chatModel, messages: [], stream: false, options: { num_ctx: 12288 } },
      signal, timeout: 120000,
    });
    if ((await response.json()).done !== true) throw new Error('Ollama could not load the chat model.');
    this.chatReady = true;
  }

  async perform(action, signal) {
    if (action === 'check' || !this.info) await this.inspect(signal);
    if (action === 'runtime') {
      await this.prepareRuntime(signal);
      if (localModel(this.models, this.chatModel)) await this.verifyChat(signal);
    }
    if (action === 'search' || (action === 'all' && !this.searchReady)) await this.prepareSearch(signal);
    if (action === 'chat' || action === 'all') {
      await this.prepareRuntime(signal);
      if (!this.chatReady || !localModel(this.models, this.chatModel)) await this.prepareChat(signal);
    }
    if (action === 'finish') {
      this.report('check', 'Opening workspace…');
      if (!this.searchReady || !this.chatReady || !localModel(await this.runtime.models(this.info.provider.port, signal), this.chatModel)) {
        this.chatReady = false;
        throw new Error('Check the runtime and both models before opening the workspace.');
      }
      if (this.chatModel !== this.info.provider.model) {
        await this.engine({ action: 'settings', model: this.chatModel, port: this.info.provider.port }, signal);
      }
      const temporary = `${this.marker}.${randomUUID()}.tmp`;
      try {
        await fsp.writeFile(temporary, '1\n', { flag: 'wx' });
        await fsp.rename(temporary, this.marker);
      } finally {
        await fsp.rm(temporary, { force: true });
      }
      this.complete = true;
    }
  }

  stop() {
    this.operation?.abort();
    this.runtime.stop();
  }
}

module.exports = DesktopSetup;
