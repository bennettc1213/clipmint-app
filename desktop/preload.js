// Safe bridge from the Clipmint page to desktop-only features (link downloads).
const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('clipmintDesktop', {
  links: true,
  fetchLink: (url, quality) => ipcRenderer.invoke('cm:fetchLink', { url: String(url), quality: String(quality) }),
  cancelLink: () => ipcRenderer.invoke('cm:cancelLink'),
  openDownloads: () => ipcRenderer.invoke('cm:openDownloads'),
  onLinkProgress: (cb) => { const h = (_e, d) => cb(d); ipcRenderer.on('cm:linkProgress', h); return () => ipcRenderer.removeListener('cm:linkProgress', h); },
});
