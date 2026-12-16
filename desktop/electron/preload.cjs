const { contextBridge, ipcRenderer } = require('electron');

async function invoke(channel, input) {
  const response = await ipcRenderer.invoke(channel, input);
  if (response.error) throw new Error(response.error);
  return response.result;
}

contextBridge.exposeInMainWorld('localAI', {
  platform: process.platform,
  status: () => invoke('workspace:status'),
  index: () => invoke('workspace:index'),
  addFolder: () => invoke('workspace:add'),
  removeFolder: (folder) => invoke('workspace:remove', folder),
  saveSettings: (settings) => invoke('workspace:settings', settings),
  ask: (request) => invoke('chat:ask', request),
  stop: () => invoke('chat:stop'),
  previewSource: (source) => invoke('source:preview', source),
  openSource: (source) => invoke('source:open', source),
});
