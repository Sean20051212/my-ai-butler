// Bridge between the sandboxed chat app (ui/) and the Electron main process.
// Only these few calls are exposed; the page gets no Node.js access.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('butler', {
  getToken: () => ipcRenderer.invoke('auth:token'),
  pickFolder: () => ipcRenderer.invoke('dialog:pick-folder'),
  openPet: () => ipcRenderer.invoke('pet:open'),
  closePet: () => ipcRenderer.invoke('pet:close'),
  isPetOpen: () => ipcRenderer.invoke('pet:is-open'),
  onPetState: (callback) => {
    const listener = (_event, open) => callback(!!open);
    ipcRenderer.on('pet:state', listener);
    return () => ipcRenderer.removeListener('pet:state', listener);
  },
});
