let activeRequest;

async function engine(action, input) {
  const response = await fetch('/api/engine', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-LocalAI-Client': '1' },
    body: JSON.stringify({ ...input, action }),
  });
  const result = await response.json();
  if (result.error && !(action === 'ask' && result.errorAction === 'model-settings')) throw new Error(result.error);
  return result.errorAction ? { error: result.error, action: result.errorAction } : result;
}

export default window.localAI ?? {
  platform: 'browser',
  status: () => engine('status'),
  index: () => engine('index'),
  addFolder: (path) => engine('register', { path }),
  removeFolder: (path) => window.confirm('Remove this folder from LocalAI? Your files will stay in the original folder.')
    ? engine('remove', { path }) : Promise.resolve(null),
  saveSettings: (settings) => engine('settings', settings),
  async ask(request) {
    const id = crypto.randomUUID();
    activeRequest = id;
    try { return await engine('ask', { ...request, id }); }
    finally { if (activeRequest === id) activeRequest = undefined; }
  },
  stop: () => activeRequest ? engine('stop', { id: activeRequest }) : Promise.resolve(false),
  previewSource: (source) => engine('preview', source),
  async openSource(path) {
    const source = await engine('source', { path });
    const link = document.createElement('a');
    link.href = `/api/source?${new URLSearchParams({ path: source.path })}`;
    link.download = '';
    link.click();
  },
};
