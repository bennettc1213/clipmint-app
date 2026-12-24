// End-to-end self-test, only used when CLIPMINT_SMOKE=<video path> is set (CI).
// Loads the video, waits for transcription + clips, opens the first clip, exports it, writes a JSON report and quits.
const { app } = require('electron');
const fs = require('fs');
const path = require('path');

const PAGE_SCRIPT = `(() => {
  const say = (type, msg) => console.log('CLIPMINT_SMOKE ' + JSON.stringify({ type, msg }));
  const $ = (id) => document.getElementById(id);
  let phase = 'clips', lastNote = 0, t = Date.now();
  const timer = setInterval(() => {
    try {
      const err = $('errBox');
      if (err && !err.hidden) { clearInterval(timer); return say('fail', err.textContent); }
      if (Date.now() - lastNote > 30000) { lastNote = Date.now(); const w = document.querySelector('#work:not([hidden])'); say('note', phase + ' · ' + ((w && w.innerText) || ($('eExpTxt') || {}).textContent || '').replace(/\\s+/g, ' ').slice(0, 140)); }
      if (phase === 'clips' && !$('results').hidden && document.querySelectorAll('.clip').length) {
        say('step', document.querySelectorAll('.clip').length + ' clip(s) found'); phase = 'open'; t = Date.now();
        document.querySelector('.clip .thumb').click();
      } else if (phase === 'open' && $('eExport') && $('eExport').offsetParent && Date.now() - t > 2500) {
        say('step', 'editor open, exporting'); phase = 'export'; $('eExport').click();
      } else if (phase === 'export') {
        const o = $('eOut'), txt = ($('eExpTxt') || {}).textContent || '';
        if (o && !o.hidden && /Done/.test(txt)) { clearInterval(timer); say('done', txt); }
      }
    } catch (e) { say('note', 'check error: ' + e.message); }
  }, 1000);
})()`;

module.exports = function smoke(win) {
  const video = path.resolve(process.env.CLIPMINT_SMOKE || 'x'), out = process.env.CLIPMINT_SMOKE_OUT || 'smoke-result.json';
  const t0 = Date.now(), log = [], errors = [];
  let ended = false;
  const step = (m) => { const s = `[${((Date.now() - t0) / 1000).toFixed(1)}s] ${m}`; log.push(s); console.log('SMOKE', s); };
  const finish = (ok, why) => {
    if (ended) return; ended = true;
    const r = { ok, why, platform: process.platform, arch: process.arch, electron: process.versions.electron, seconds: (Date.now() - t0) / 1000, log, errors };
    try { fs.writeFileSync(out, JSON.stringify(r, null, 2)); } catch {}
    console.log('SMOKE RESULT', JSON.stringify(r));
    setTimeout(() => app.exit(ok ? 0 : 1), 200);
  };
  setTimeout(() => finish(false, 'timed out after 20 min'), 20 * 60 * 1000);
  const wc = win.webContents;
  wc.on('console-message', (...a) => {
    const ev = a[0] && a[0].message !== undefined ? a[0] : null;
    const level = ev ? ev.level : a[1], msg = String(ev ? ev.message : a[2]);
    if (msg.startsWith('CLIPMINT_SMOKE ')) {
      const { type, msg: m } = JSON.parse(msg.slice(15));
      if (type === 'fail') return finish(false, m);
      if (type === 'done') {
        const mb = parseFloat((m.match(/([\d.]+) MB/) || [])[1] || '0'); step('export: ' + m);
        if (!process.env.CLIPMINT_SMOKE_REALSAVE) return finish(mb > 0.05, m);
        // check the clip really landed in Downloads/Clipmint
        const dir = path.join(app.getPath('downloads'), 'Clipmint');
        let tries = 0; const iv = setInterval(() => {
          const files = fs.existsSync(dir) ? fs.readdirSync(dir).filter((f) => /\.(mp4|webm)$/.test(f)) : [];
          if (files.length) { clearInterval(iv); const sz = fs.statSync(path.join(dir, files[0])).size; step('saved ' + path.join(dir, files[0]) + ' (' + (sz / 1048576).toFixed(1) + ' MB)'); finish(sz > 50000, m + ' · saved to ' + dir); }
          else if (++tries > 30) { clearInterval(iv); finish(false, 'export finished but no file was saved in ' + dir); }
        }, 500);
        return;
      }
      return step((type === 'note' ? '… ' : '') + m);
    }
    if (level === 'error' || level === 3) errors.push(msg.slice(0, 300));
    if (process.env.CLIPMINT_SMOKE_VERBOSE) console.log('PAGE', level, msg.slice(0, 200));
  });
  wc.on('render-process-gone', (e, d) => finish(false, 'renderer crashed: ' + d.reason));
  if (!process.env.CLIPMINT_SMOKE_REALSAVE) wc.session.on('will-download', (e, item) => item.setSavePath(path.join(app.getPath('temp'), item.getFilename())));
  wc.once('did-finish-load', async () => {
    try {
      step('page loaded');
      await new Promise((r) => setTimeout(r, 2000));
      if (process.env.CLIPMINT_SMOKE_LINK) {
        step('downloading link ' + process.env.CLIPMINT_SMOKE_LINK);
        const r = await wc.executeJavaScript(`new Promise((res) => { const D = window.clipmintDesktop; if (!D) return res({ ok: false, error: 'no desktop bridge' }); const off = D.onLinkProgress((d) => { if (/%/.test(d.msg)) console.log('CLIPMINT_SMOKE ' + JSON.stringify({ type: 'note', msg: d.msg })); }); D.fetchLink(${JSON.stringify(process.env.CLIPMINT_SMOKE_LINK)}, '1080').then((r) => { off(); res(r); }); })`);
        if (!r.ok) return finish(false, 'link download failed: ' + r.error);
        step('link downloaded: ' + r.title);
        await wc.executeJavaScript(`(()=>{const s=document.getElementById('len'); if(s){s.value='auto'; s.dispatchEvent(new Event('change',{bubbles:true}));}})()`).catch(() => {});
        await wc.executeJavaScript(PAGE_SCRIPT + `;document.getElementById('goBtn').click()`);
        return step('started');
      }
      if (!fs.existsSync(video)) return finish(false, 'test video not found: ' + video);
      await wc.executeJavaScript(`(()=>{const s=document.getElementById('len'); if(s){s.value='auto'; s.dispatchEvent(new Event('change',{bubbles:true}));}})()`).catch(() => {});
      wc.debugger.attach('1.3');
      const { root } = await wc.debugger.sendCommand('DOM.getDocument', {});
      const { nodeId } = await wc.debugger.sendCommand('DOM.querySelector', { nodeId: root.nodeId, selector: '#file' });
      await wc.debugger.sendCommand('DOM.setFileInputFiles', { nodeId, files: [video] });
      wc.debugger.detach();
      step('video attached');
      await wc.executeJavaScript(PAGE_SCRIPT + `;document.getElementById('goBtn').click()`);
      step('started');
    } catch (e) { finish(false, String((e && e.message) || e)); }
  });
};
