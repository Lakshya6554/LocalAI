const { contextBridge, ipcRenderer } = require('electron');

async function invoke(channel, input) {
  const response = await ipcRenderer.invoke(channel, input);
  if (response.error) {
    if (channel === 'chat:ask' && response.action === 'model-settings') return { error: response.error, action: response.action };
    throw new Error(response.error);
  }
  return response.result;
}

contextBridge.exposeInMainWorld('localAI', {
  platform: process.platform,
  setupStatus: () => invoke('setup:status'),
  runSetup: (action) => invoke('setup:run', action),
  cancelSetup: () => invoke('setup:cancel'),
  status: () => invoke('workspace:status'),
  index: () => invoke('workspace:index'),
  addFolder: (path) => invoke('workspace:add', path),
  removeFolder: (folder) => invoke('workspace:remove', folder),
  saveSettings: (settings) => invoke('workspace:settings', settings),
  ask: (request) => invoke('chat:ask', request),
  stop: () => invoke('chat:stop'),
  previewSource: (source) => invoke('source:preview', source),
  openSource: (source) => invoke('source:open', source),
});
