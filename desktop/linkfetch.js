// Clipmint desktop: download a video from a link (YouTube, Twitch, and the ~1,800 sites yt-dlp supports).
// yt-dlp and ffmpeg are fetched from their official GitHub releases the first time a link is used,
// kept in the app's data folder, and never bundled with Clipmint itself.
const { app, net } = require('electron');
const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');
const zlib = require('zlib');

const TOOLS = () => path.join(app.getPath('userData'), 'tools');
const DL = () => path.join(app.getPath('userData'), 'downloads');
const exe = (n) => (process.platform === 'win32' ? n + '.exe' : n);

function ytdlpAsset() {
  if (process.platform === 'win32') return 'yt-dlp.exe';
  if (process.platform === 'darwin') return 'yt-dlp_macos';
  return process.arch === 'arm64' ? 'yt-dlp_linux_aarch64' : 'yt-dlp_linux';
}
function ffmpegAsset() {
  const plat = process.platform === 'win32' ? 'win32' : process.platform; // darwin, linux
  const arch = process.platform === 'win32' ? 'x64' : process.arch === 'arm64' ? 'arm64' : 'x64'; // Windows on ARM runs the x64 build
  return `ffmpeg-${plat}-${arch}.gz`;
}

async function download(url, dest, onProgress) {
  const res = await net.fetch(url, { redirect: 'follow' });
  if (!res.ok) throw new Error(`Download failed (${res.status}) for ${url}`);
  const total = +res.headers.get('content-length') || 0;
  const tmp = dest + '.part';
  const out = fs.createWriteStream(tmp);
  let got = 0;
  const reader = res.body.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    got += value.length;
    if (!out.write(Buffer.from(value))) await new Promise((r) => out.once('drain', r));
    if (total) onProgress?.(got / total);
  }
  await new Promise((r, j) => out.end((e) => (e ? j(e) : r())));
  fs.renameSync(tmp, dest);
}

async function ensureTools(say) {
  fs.mkdirSync(TOOLS(), { recursive: true });
  const ytdlp = path.join(TOOLS(), exe('yt-dlp')), ffmpeg = path.join(TOOLS(), exe('ffmpeg'));
  if (!fs.existsSync(ytdlp)) {
    say('Setting up the link downloader (first time only)…', 0);
    await download(`https://github.com/yt-dlp/yt-dlp/releases/latest/download/${ytdlpAsset()}`, ytdlp, (p) => say('Getting yt-dlp…', p * 0.3));
    if (process.platform !== 'win32') fs.chmodSync(ytdlp, 0o755);
  }
  if (!fs.existsSync(ffmpeg)) {
    say('Getting ffmpeg for 1080p (first time only)…', 0.3);
    // pinned release with stable file names (no GitHub API call, so no rate limits); newer tag tried first
    let url = null;
    for (const tag of ['b6.1.1', 'b6.0']) {
      const u = `https://github.com/eugeneware/ffmpeg-static/releases/download/${tag}/${ffmpegAsset()}`;
      try { const h = await net.fetch(u, { method: 'HEAD', redirect: 'follow' }); if (h.ok) { url = u; break; } } catch {}
    }
    if (!url) throw new Error('Could not reach the ffmpeg download (' + ffmpegAsset() + '). Check your internet connection and try again.');
    const gz = ffmpeg + '.gz';
    await download(url, gz, (p) => say('Getting ffmpeg…', 0.3 + p * 0.7));
    await new Promise((res, rej) => fs.createReadStream(gz).pipe(zlib.createGunzip()).pipe(fs.createWriteStream(ffmpeg)).on('finish', res).on('error', rej));
    fs.unlinkSync(gz);
    if (process.platform !== 'win32') fs.chmodSync(ffmpeg, 0o755);
  }
  // keep yt-dlp current (sites change often); at most once a day, quietly
  const stamp = path.join(TOOLS(), 'last-update');
  const last = fs.existsSync(stamp) ? +fs.readFileSync(stamp, 'utf8') : 0;
  if (Date.now() - last > 24 * 3600 * 1000) {
    say('Checking the link downloader is up to date…', null);
    await new Promise((r) => { const p = spawn(ytdlp, ['-U'], { windowsHide: true }); p.on('close', r); p.on('error', r); setTimeout(() => { try { p.kill(); } catch {} r(); }, 60000); });
    fs.writeFileSync(stamp, String(Date.now()));
  }
  return { ytdlp, ffmpeg };
}

// remove our own downloads older than 3 days (they are copies of online videos, often several GB)
function cleanOld() {
  try {
    const dir = DL(); if (!fs.existsSync(dir)) return;
    for (const f of fs.readdirSync(dir)) { const p = path.join(dir, f); try { if (Date.now() - fs.statSync(p).mtimeMs > 3 * 86400000) fs.rmSync(p, { force: true }); } catch {} }
  } catch {}
}

let current = null;
function cancel() { if (current) { try { current.kill(); } catch {} current = null; } }

const FORMATS = {
  '720': ['-S', 'res:720,vcodec:avc1,acodec:m4a', '-f', 'bv*[height<=720]+ba/b[height<=720]/bv*+ba/b'],
  '1080': ['-S', 'res:1080,vcodec:avc1,acodec:m4a', '-f', 'bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b'],
  best: ['-S', 'res,fps,vcodec:avc1,acodec:m4a', '-f', 'bv*+ba/b'],
};

async function fetchLink(url, quality, say) {
  if (!/^https?:\/\//i.test(url)) throw new Error('Paste a full link starting with https://');
  cleanOld();
  const { ytdlp, ffmpeg } = await ensureTools(say);
  fs.mkdirSync(DL(), { recursive: true });
  const args = [
    '--no-playlist', '--newline', '--no-mtime', '--restrict-filenames', '--windows-filenames',
    '--ffmpeg-location', ffmpeg,
    ...(FORMATS[quality] || FORMATS['1080']),
    '--merge-output-format', 'mp4', '--remux-video', 'mp4',
    '-o', path.join(DL(), '%(title).70B [%(id)s].%(ext)s'),
    '--progress-template', 'download:CMPROG %(progress._percent_str)s|%(progress._eta_str)s|%(progress._speed_str)s|%(info.format_id)s',
    '--print', 'after_move:CMFILE %(filepath)s',
    '--print', 'before_dl:CMINFO %(title).80s|%(height)s|%(duration)s',
    ...(process.env.CLIPMINT_YTDLP_ARGS ? process.env.CLIPMINT_YTDLP_ARGS.split(' ') : []),
    url,
  ];
  say('Starting download…', 0);
  return await new Promise((resolve, reject) => {
    const p = spawn(ytdlp, args, { windowsHide: true });
    current = p;
    let file = null, errText = '', title = '', streams = 0, lastPct = -1;
    const onLine = (line) => {
      line = line.trim(); if (!line) return;
      if (line.startsWith('CMINFO ')) { const [t, h] = line.slice(7).split('|'); title = t; say(`Downloading “${t}”${h && h !== 'NA' ? ` · ${h}p` : ''}…`, 0); return; }
      if (line.startsWith('CMFILE ')) { file = line.slice(7); return; }
      if (line.startsWith('CMPROG ')) {
        const [pct, eta, speed] = line.slice(7).split('|');
        let v = parseFloat(pct) / 100; if (!isFinite(v)) return;
        if (v < lastPct - 0.5) streams++; // second stream (audio) started
        lastPct = v;
        const overall = streams ? 0.9 + v * 0.08 : v * 0.9;
        say(`Downloading${title ? ` “${title.slice(0, 40)}”` : ''} · ${Math.round(overall * 100)}%${eta && eta.trim() !== 'NA' ? ` · ${eta.trim()} left` : ''}${speed && !/NA|Unknown/.test(speed) ? ` · ${speed.trim()}` : ''}`, overall);
        return;
      }
      if (/\[Merger\]|\[VideoRemuxer\]|\[FixupM3u8\]/.test(line)) say('Joining video and audio…', 0.99);
      if (/^ERROR:/.test(line)) errText = line.replace(/^ERROR:\s*(\[[^\]]+\]\s*[^:]+:\s*)?/, '');
    };
    let buf = '';
    const feed = (d) => { buf += d.toString(); const parts = buf.split(/\r?\n|\r/); buf = parts.pop(); parts.forEach(onLine); };
    p.stdout.on('data', feed); p.stderr.on('data', feed);
    p.on('error', (e) => { current = null; reject(new Error('Could not start the downloader: ' + e.message)); });
    p.on('close', (code) => {
      current = null; if (buf) onLine(buf);
      if (code === 0 && file && fs.existsSync(file)) return resolve({ file, title });
      if (code === null || code === 143 || code === 15) return reject(new Error('Download cancelled.'));
      let msg = errText || 'The download failed.';
      if (/confirm you.?re not a bot|Sign in to confirm/i.test(msg)) msg = 'YouTube asked to confirm you’re not a bot (this happens on some networks and VPNs). Try again later or from another network, or download the video and drop the file in instead.';
      else if (/Private video|members-only|Join this channel|age/i.test(msg)) msg = 'This video is private, members-only or age-restricted, so it can’t be downloaded from a link.';
      else if (/Unsupported URL/i.test(msg)) msg = 'That link isn’t a supported video page.';
      reject(new Error(msg));
    });
  });
}

module.exports = { fetchLink, cancel, ensureTools, DL };
