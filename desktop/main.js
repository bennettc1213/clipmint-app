// Clipmint desktop: serves the web app from a private local server and opens it in its own window.
const { app, BrowserWindow, shell, net, ipcMain } = require('electron');
const links = require('./linkfetch');
const http = require('http');
const fs = require('fs');
const path = require('path');
const SMOKE = !!(process.env.CLIPMINT_SMOKE || process.env.CLIPMINT_SMOKE_LINK);
// Computers without a usable GPU (VMs, some Linux setups) fall back to software WebGL instead of hanging on face tracking.
app.commandLine.appendSwitch('enable-unsafe-swiftshader');
if (SMOKE) { app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required'); app.commandLine.appendSwitch('no-sandbox'); }

const ROOT = app.isPackaged ? path.join(process.resourcesPath, 'web') : path.join(__dirname, '..', 'web');
const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.wasm': 'application/wasm', '.json': 'application/json',
  '.webmanifest': 'application/manifest+json', '.png': 'image/png', '.svg': 'image/svg+xml', '.woff2': 'font/woff2', '.txt': 'text/plain', '.css': 'text/css' };

function serve() {
  return new Promise((resolve) => {
    const srv = http.createServer((req, res) => {
      let p = decodeURIComponent(new URL(req.url, 'http://x').pathname);
      if (p.endsWith('/')) p += 'index.html';
      const file = path.normalize(path.join(ROOT, p));
      if (!file.startsWith(ROOT)) { res.writeHead(403); return res.end(); }
      fs.stat(file, (err, st) => {
        if (err || !st.isFile()) { res.writeHead(404); return res.end('Not found'); }
        res.writeHead(200, { 'Content-Type': MIME[path.extname(file)] || 'application/octet-stream', 'Content-Length': st.size, 'Cache-Control': 'no-cache', 'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'credentialless' });
        fs.createReadStream(file).pipe(res);
      });
    });
    srv.listen(0, '127.0.0.1', () => resolve(srv.address().port));
  });
}

/* ---------- update check: tell the user when a newer version is on GitHub ---------- */
const REPO = 'bennettc1213/clipmint-app';
const newer = (a, b) => { const x = a.split('.').map(Number), y = b.split('.').map(Number); for (let i = 0; i < 3; i++) { if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0); } return false; };
function downloadName() {
  const arm = process.arch === 'arm64';
  if (process.platform === 'win32') return process.env.PORTABLE_EXECUTABLE_FILE ? 'Clipmint-Windows-Portable.exe' : arm ? 'Clipmint-Windows-arm64.exe' : 'Clipmint-Windows-x64.exe';
  if (process.platform === 'darwin') return 'Clipmint-macOS.dmg';
  if (process.env.APPIMAGE) return arm ? 'Clipmint-Linux-arm64.AppImage' : 'Clipmint-Linux-x64.AppImage';
  return arm ? 'Clipmint-Linux-arm64.AppImage' : 'Clipmint-Linux-x64.deb';
}
let shownVersion = null;
async function checkForUpdate(win) {
  if (process.env.CLIPMINT_UPDATE_PROBE) console.log('UPDATE CHECK START');
  try {
    const res = await net.fetch(`https://api.github.com/repos/${REPO}/releases/latest`, { headers: { Accept: 'application/vnd.github+json', 'User-Agent': 'Clipmint' } });
    if (process.env.CLIPMINT_UPDATE_PROBE) console.log('UPDATE CHECK STATUS', res.status);
    if (!res.ok) return;
    const rel = await res.json();
    const latest = String(rel.tag_name || '').replace(/^v/, ''), current = process.env.CLIPMINT_FAKE_VERSION || app.getVersion();
    if (!/^\d+\.\d+\.\d+$/.test(latest) || !newer(latest, current) || shownVersion === latest || win.isDestroyed()) return;
    shownVersion = latest;
    const info = { latest, current, url: `https://github.com/${REPO}/releases/latest/download/${downloadName()}`, notes: rel.html_url || `https://github.com/${REPO}/releases/latest` };
    await win.webContents.executeJavaScript(`(() => {
      const i = ${JSON.stringify(info)};
      document.getElementById('cmUpdate')?.remove();
      const d = document.createElement('div'); d.id = 'cmUpdate';
      d.setAttribute('role', 'status');
      d.style.cssText = 'position:fixed;right:18px;bottom:18px;z-index:99999;display:flex;gap:10px;align-items:center;padding:12px 14px 12px 16px;border-radius:14px;background:#10231b;color:#fff;font:500 14px/1.3 Inter,system-ui,sans-serif;box-shadow:0 12px 40px #0004;max-width:min(460px,calc(100vw - 36px))';
      const t = document.createElement('span'); t.textContent = 'Clipmint ' + i.latest + ' is available (you have ' + i.current + ').';
      const a = document.createElement('a'); a.href = i.url; a.target = '_blank'; a.textContent = 'Download update';
      a.style.cssText = 'background:#3ddc97;color:#062;padding:7px 12px;border-radius:999px;text-decoration:none;font-weight:600;white-space:nowrap';
      const n = document.createElement('a'); n.href = i.notes; n.target = '_blank'; n.textContent = "What's new"; n.style.cssText = 'color:#bfe;white-space:nowrap';
      const x = document.createElement('button'); x.textContent = '✕'; x.setAttribute('aria-label', 'Dismiss');
      x.style.cssText = 'background:none;border:0;color:#fff9;font-size:15px;cursor:pointer;padding:4px;min-height:0;width:auto';
      x.onclick = () => d.remove();
      d.append(t, a, n, x); document.body.append(d);
    })()`);
    if (process.env.CLIPMINT_UPDATE_PROBE) { console.log('UPDATE BANNER:', await win.webContents.executeJavaScript(`document.getElementById('cmUpdate').innerText + ' | ' + document.querySelector('#cmUpdate a').href`)); app.exit(0); }
  } catch (e) { if (process.env.CLIPMINT_UPDATE_PROBE) console.log('UPDATE CHECK FAILED:', e.message); }
}

async function createWindow() {
  const port = await serve();
  const win = new BrowserWindow({ width: 1440, height: 900, minWidth: 900, minHeight: 600, title: 'Clipmint', backgroundColor: '#f6f6f3',
    icon: path.join(__dirname, 'build', 'icon.png'), autoHideMenuBar: true, webPreferences: { contextIsolation: true, sandbox: true, preload: path.join(__dirname, 'preload.js') } });
  // links (API key pages, GitHub) open in the normal browser
  win.webContents.setWindowOpenHandler(({ url }) => { shell.openExternal(url); return { action: 'deny' }; });
  win.webContents.on('will-navigate', (e, url) => { if (!url.startsWith(`http://127.0.0.1:${port}`)) { e.preventDefault(); shell.openExternal(url); } });
  if (SMOKE) require('./smoke')(win);
  win.loadURL(`http://127.0.0.1:${port}/index.html`);
  if (!SMOKE || process.env.CLIPMINT_SMOKE_REALSAVE) {
    // exported clips go straight to Downloads/Clipmint (no save dialog for every clip)
    win.webContents.session.on('will-download', (_e, item) => {
      const fs = require('fs');
      const dir = path.join(app.getPath('downloads'), 'Clipmint'); fs.mkdirSync(dir, { recursive: true });
      const base = item.getFilename().replace(/[<>:"/\\|?*\x00-\x1f]/g, '_') || 'clip.mp4';
      const ext = path.extname(base), stem = base.slice(0, base.length - ext.length);
      let file = path.join(dir, base), n = 2;
      while (fs.existsSync(file)) file = path.join(dir, `${stem} (${n++})${ext}`);
      item.setSavePath(file);
      item.once('done', (_ev, state) => { if (process.env.CLIPMINT_DEBUG) console.log('DOWNLOAD', state, file, require('fs').existsSync(file)); if (state === 'completed' && !win.isDestroyed()) win.webContents.send('cm:saved', { path: file, name: path.basename(file) }); });
    });
    if (!SMOKE) win.webContents.on('did-finish-load', () => setTimeout(() => checkForUpdate(win), 3000));
    if (!SMOKE) { const iv = setInterval(() => (win.isDestroyed() ? clearInterval(iv) : checkForUpdate(win)), 6 * 3600 * 1000); }
  }
}

/* ---------- links: download with yt-dlp, then hand the file to the page as if the user picked it ---------- */
async function giveFileToPage(wc, file) {
  const dbg = wc.debugger;
  const was = dbg.isAttached();
  if (!was) dbg.attach('1.3');
  try {
    const { root } = await dbg.sendCommand('DOM.getDocument', {});
    const { nodeId } = await dbg.sendCommand('DOM.querySelector', { nodeId: root.nodeId, selector: '#file' });
    await dbg.sendCommand('DOM.setFileInputFiles', { nodeId, files: [file] });
  } finally { if (!was) try { dbg.detach(); } catch {} }
}
ipcMain.handle('cm:fetchLink', async (e, { url, quality }) => {
  const wc = e.sender;
  const say = (msg, p) => { if (!wc.isDestroyed()) wc.send('cm:linkProgress', { msg, p }); };
  try {
    const { file, title } = await links.fetchLink(url, quality, say);
    say('Downloaded · loading video…', 1);
    await giveFileToPage(wc, file);
    return { ok: true, title, file };
  } catch (err) { return { ok: false, error: String(err && err.message || err) }; }
});
ipcMain.handle('cm:showItem', (_e, p) => { shell.showItemInFolder(p); return true; });
ipcMain.handle('cm:cancelLink', () => { links.cancel(); return true; });
ipcMain.handle('cm:openDownloads', () => { require('fs').mkdirSync(links.DL(), { recursive: true }); return shell.openPath(links.DL()); });

app.whenReady().then(createWindow);
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
