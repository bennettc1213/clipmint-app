#!/usr/bin/env python3
"""Clipmint local companion: serves the web app and downloads videos from a pasted link.

Browsers cannot run yt-dlp, so when Clipmint runs locally this script does both jobs:
serve ../web on http://127.0.0.1:8080 (like scripts/serve.ps1 / python3 -m http.server)
and expose a small JSON API the web page uses to download a YouTube/Twitch link with
yt-dlp on this computer, then hand the file to the page. yt-dlp and ffmpeg are fetched
from their official GitHub releases the first time a link is used (same as the desktop
app's desktop/linkfetch.js), kept in ~/.clipmint/tools, and never bundled.

Loopback only: the server refuses to bind a non-local address. Downloaded files are
kept in ~/.clipmint/downloads and removed after 3 days, like the desktop app.

Overrides (for development/tests): CLIPMINT_LINK_HOME, CLIPMINT_YTDLP, CLIPMINT_FFMPEG.
"""
import argparse
import gzip
import json
import os
import platform
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MIME = {'.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.wasm': 'application/wasm',
        '.json': 'application/json', '.webmanifest': 'application/manifest+json', '.png': 'image/png',
        '.svg': 'image/svg+xml', '.woff2': 'font/woff2', '.txt': 'text/plain', '.css': 'text/css',
        '.mp4': 'video/mp4', '.mov': 'video/quicktime', '.webm': 'video/webm', '.mkv': 'video/x-matroska',
        '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.m4a': 'audio/mp4'}
FORMATS = {
    '720': ['-S', 'res:720,vcodec:avc1,acodec:m4a', '-f', 'bv*[height<=720]+ba/b[height<=720]/bv*+ba/b'],
    '1080': ['-S', 'res:1080,vcodec:avc1,acodec:m4a', '-f', 'bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b'],
    'best': ['-S', 'res,fps,vcodec:avc1,acodec:m4a', '-f', 'bv*+ba/b'],
}

WEB_ROOT = (Path(__file__).resolve().parent.parent / 'web')


def link_home() -> Path:
    return Path(os.environ.get('CLIPMINT_LINK_HOME') or Path.home() / '.clipmint')


def tools_dir() -> Path:
    return link_home() / 'tools'


def downloads_dir() -> Path:
    return link_home() / 'downloads'


def _exe(name):
    return name + '.exe' if os.name == 'nt' else name


def _is_arm64():
    return platform.machine().lower() in ('arm64', 'aarch64')


def ytdlp_asset():
    if os.name == 'nt':
        return 'yt-dlp.exe'
    if sys.platform == 'darwin':
        return 'yt-dlp_macos'
    return 'yt-dlp_linux_aarch64' if _is_arm64() else 'yt-dlp_linux'


def ffmpeg_asset():
    plat = 'win32' if os.name == 'nt' else sys.platform  # darwin, linux
    arch = 'arm64' if _is_arm64() else 'x64'  # Windows on ARM runs the x64 build
    return f'ffmpeg-{plat}-{arch}.gz'


def _download(url, dest: Path):
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + '.part')
    req = urllib.request.Request(url, headers={'User-Agent': 'Clipmint'})
    with urllib.request.urlopen(req) as res, open(tmp, 'wb') as out:
        shutil.copyfileobj(res, out, 1024 * 256)
    tmp.replace(dest)


def _cmd_from_env(value):
    # Accept a plain path or a quoted command ("python" "fake-yt-dlp.py"); quotes keep
    # paths with spaces (and backslashes on Windows) intact.
    parts = re.findall(r'"[^"]+"|\S+', value)
    return [p[1:-1] if len(p) > 1 and p[0] == '"' else p for p in parts]


def ensure_tools(say):
    """Return ([yt-dlp argv...], ffmpeg path or None), fetching tools first time like the desktop app."""
    tools = tools_dir()
    tools.mkdir(parents=True, exist_ok=True)
    ytdlp_bin = tools / _exe('yt-dlp')
    owned = False
    env_cmd = os.environ.get('CLIPMINT_YTDLP')
    if env_cmd:
        ytdlp = _cmd_from_env(env_cmd)
    elif shutil.which('yt-dlp'):
        ytdlp = [shutil.which('yt-dlp')]
    else:
        if not ytdlp_bin.exists():
            say('Setting up the link downloader (first time only)…', 0)
            _download(f'https://github.com/yt-dlp/yt-dlp/releases/latest/download/{ytdlp_asset()}', ytdlp_bin)
            if os.name != 'nt':
                ytdlp_bin.chmod(0o755)
        ytdlp, owned = [str(ytdlp_bin)], True

    ffmpeg_bin = tools / _exe('ffmpeg')
    env_ff = os.environ.get('CLIPMINT_FFMPEG')
    if env_ff:
        ffmpeg = env_ff
    elif shutil.which('ffmpeg'):
        ffmpeg = shutil.which('ffmpeg')
    elif ffmpeg_bin.exists():
        ffmpeg = str(ffmpeg_bin)
    else:
        ffmpeg = None
        try:
            say('Getting ffmpeg for 1080p (first time only)…', 0.3)
            req = urllib.request.Request('https://api.github.com/repos/eugeneware/ffmpeg-static/releases/latest',
                                         headers={'User-Agent': 'Clipmint', 'Accept': 'application/vnd.github+json'})
            with urllib.request.urlopen(req) as res:
                rel = json.load(res)
            asset = next(a for a in rel.get('assets', []) if a.get('name') == ffmpeg_asset())
            gz = ffmpeg_bin.with_suffix('.gz')
            _download(asset['browser_download_url'], gz)
            with gzip.open(gz, 'rb') as src, open(ffmpeg_bin, 'wb') as out:
                shutil.copyfileobj(src, out, 1024 * 256)
            gz.unlink(missing_ok=True)
            if os.name != 'nt':
                ffmpeg_bin.chmod(0o755)
            ffmpeg = str(ffmpeg_bin)
        except Exception:
            ffmpeg = None  # yt-dlp can still fall back to a single-file format

    if owned:  # keep our yt-dlp current (sites change often); at most once a day, quietly
        stamp = tools / 'last-update'
        try:
            last = int(stamp.read_text())
        except Exception:
            last = 0
        import time
        if time.time() - last > 86400:
            try:
                subprocess.run([*ytdlp, '-U'], timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            except Exception:
                pass
            stamp.write_text(str(int(time.time())))
    return ytdlp, ffmpeg


def clean_old(days=3):
    """Remove our own downloads older than 3 days (they are copies of online videos, often several GB)."""
    import time
    try:
        dl = downloads_dir()
        if not dl.exists():
            return
        for p in dl.iterdir():
            try:
                if p.is_file() and time.time() - p.stat().st_mtime > days * 86400:
                    p.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass


def friendly_error(msg):
    msg = re.sub(r'^(\[[^\]]+\]\s*[^:]+:\s*)?', '', msg or '').strip()
    if re.search(r'confirm you.?re not a bot|Sign in to confirm', msg, re.I):
        return ('YouTube asked to confirm you\u2019re not a bot (this happens on some networks and VPNs). '
                'Try again later or from another network, or download the video and drop the file in instead.')
    if re.search(r'Private video|members-only|Join this channel|age', msg, re.I):
        return 'This video is private, members-only or age-restricted, so it can\u2019t be downloaded from a link.'
    if re.search(r'Unsupported URL', msg, re.I):
        return 'That link isn\u2019t a supported video page.'
    return msg or 'The download failed.'


def valid_url(url):
    if not isinstance(url, str) or not re.match(r'^https?://', url, re.I) or re.search(r'[\s\x00-\x1f]', url):
        return False
    try:
        return bool(urllib.parse.urlparse(url).netloc)
    except ValueError:
        return False


class Job:
    def __init__(self, job_id, url, quality):
        self.id = job_id
        self.url = url
        self.quality = quality
        self.state = 'running'  # running | done | error
        self.msg = 'Starting download\u2026'
        self.p = 0.0
        self.title = ''
        self.file_url = ''
        self.file_name = ''
        self.error = ''
        self.proc = None
        self.cancelled = False

    def say(self, msg, p=None):
        self.msg, self.p = msg, (self.p if p is None else p)

    def public(self):
        return {'id': self.id, 'state': self.state, 'msg': self.msg, 'p': self.p, 'title': self.title,
                'fileUrl': self.file_url, 'fileName': self.file_name, 'error': self.error}


JOBS = {}
TOKENS = {}
LOCK = threading.Lock()


def run_job(job: Job):
    try:
        clean_old()
        ytdlp, ffmpeg = ensure_tools(job.say)
        dl = downloads_dir()
        dl.mkdir(parents=True, exist_ok=True)
        args = [*ytdlp, '--no-playlist', '--newline', '--no-mtime', '--restrict-filenames', '--windows-filenames',
                *(['--ffmpeg-location', ffmpeg] if ffmpeg else []),
                *(FORMATS.get(job.quality) or FORMATS['1080']),
                '--merge-output-format', 'mp4', '--remux-video', 'mp4',
                '-o', str(dl / '%(title).70B [%(id)s].%(ext)s'),
                '--progress-template', 'download:CMPROG %(progress._percent_str)s|%(progress._eta_str)s|%(progress._speed_str)s|%(info.format_id)s',
                '--print', 'after_move:CMFILE %(filepath)s',
                '--print', 'before_dl:CMINFO %(title).80s|%(height)s|%(duration)s',
                job.url]
        title, file, err_text, streams, last_pct = '', None, '', 0, -1.0

        def on_line(line):
            nonlocal title, file, err_text, streams, last_pct
            line = line.strip()
            if not line:
                return
            if line.startswith('CMINFO '):
                parts = line[7:].split('|')
                t, h = parts[0], (parts[1] if len(parts) > 1 else '')
                title = t
                job.say(f'Downloading \u201c{t}\u201d \u00b7 {h}p\u2026' if h and h != 'NA' else f'Downloading \u201c{t}\u201d\u2026', 0)
            elif line.startswith('CMFILE '):
                file = line[7:].strip()
            elif line.startswith('CMPROG '):
                pct, eta, speed = (line[7:].split('|') + ['NA', 'NA'])[:3]
                try:
                    v = float(pct.strip('%')) / 100
                except ValueError:
                    return
                if v < last_pct - 0.005:
                    streams += 1  # second stream (audio) started
                last_pct = v
                overall = 0.9 + v * 0.08 if streams else v * 0.9
                eta_s = f'{eta.strip()} left' if eta.strip() != 'NA' else ''
                spd_s = speed.strip() if not re.search(r'NA|Unknown', speed) else ''
                bits = ' \u00b7 '.join(b for b in [eta_s, spd_s] if b)
                who = f' \u201c{title[:40]}\u201d' if title else ''
                job.say(f'Downloading{who} \u00b7 {round(overall * 100)}%{" \u00b7 " + bits if bits else ""}', overall)
            elif re.search(r'\[Merger\]|\[VideoRemuxer\]|\[FixupM3u8\]', line):
                job.say('Joining video and audio\u2026', 0.99)
            elif re.match(r'^ERROR:', line):
                err_text = line

        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                errors='replace', bufsize=1,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        job.proc = proc
        for line in proc.stdout:
            on_line(line)
        proc.stdout.close()
        rc = proc.wait()
        job.proc = None
        if job.cancelled:
            raise RuntimeError('Download cancelled.')
        if rc == 0 and file and Path(file).exists():
            token = secrets.token_urlsafe(18)
            with LOCK:
                TOKENS[token] = Path(file).resolve()
            job.title, job.file_name = title, Path(file).name
            job.file_url = f'/api/link-file/{token}'
            job.state, job.p = 'done', 1.0
            job.say('Downloaded \u00b7 loading video\u2026', 1)
            return
        raise RuntimeError(friendly_error(err_text))
    except Exception as e:  # noqa: BLE001 - surface any download failure to the page like the desktop app
        job.state, job.error = 'error', (str(e) if not job.cancelled else 'Download cancelled.')
        job.say(job.error, None)


def _inside(root: Path, path: Path):
    root, path = root.resolve(), path.resolve()
    return path == root or root in path.parents


class Handler(BaseHTTPRequestHandler):
    server_version = 'ClipmintLink/1.0'

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path, download_name=None):
        data = path.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', MIME.get(path.suffix.lower(), 'application/octet-stream'))
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
        self.send_header('Cross-Origin-Embedder-Policy', 'credentialless')
        if download_name:
            self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(download_name))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(url.path)
        if path == '/api/health':
            return self._json(200, {'ok': True, 'links': True})
        m = re.match(r'^/api/fetch-link/([\w-]+)$', path)
        if m:
            with LOCK:
                job = JOBS.get(m.group(1))
            return self._json(200, job.public()) if job else self._json(404, {'error': 'No such download.'})
        m = re.match(r'^/api/link-file/([\w-]+)$', path)
        if m:
            with LOCK:
                f = TOKENS.get(m.group(1))
            if f and f.exists() and _inside(downloads_dir(), f):
                return self._file(f, download_name=f.name)
            return self._json(404, {'error': 'That download is no longer available.'})
        if path.startswith('/api/'):
            return self._json(404, {'error': 'Not found.'})
        # static web app, same rules as desktop/main.js serve()
        if path.endswith('/'):
            path += 'index.html'
        f = (WEB_ROOT / path.lstrip('/'))
        if not _inside(WEB_ROOT, f) or not f.is_file():
            return self._json(404, {'error': 'Not found.'})
        return self._file(f)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        m = re.match(r'^/api/fetch-link/([\w-]+)/cancel$', path)
        if m:
            with LOCK:
                job = JOBS.get(m.group(1))
            if not job:
                return self._json(404, {'error': 'No such download.'})
            job.cancelled = True
            if job.proc:
                try:
                    job.proc.kill()
                except OSError:
                    pass
            try:
                tmp = list(downloads_dir().glob('*.part'))
                for p in tmp:
                    p.unlink(missing_ok=True)
            except OSError:
                pass
            return self._json(200, {'ok': True})
        if path != '/api/fetch-link':
            return self._json(404, {'error': 'Not found.'})
        try:
            n = int(self.headers.get('Content-Length') or 0)
            body = json.loads(self.rfile.read(n)[:16384] or b'{}')
        except Exception:
            return self._json(400, {'error': 'Bad request.'})
        url, quality = body.get('url', ''), str(body.get('quality', '1080'))
        if not valid_url(url):
            return self._json(400, {'error': 'Paste a full link starting with https://'})
        with LOCK:
            if any(j.state == 'running' for j in JOBS.values()):
                return self._json(409, {'error': 'A download is already running.'})
            job = Job(secrets.token_urlsafe(9), url, quality if quality in FORMATS else '1080')
            JOBS[job.id] = job
        threading.Thread(target=run_job, args=(job,), daemon=True).start()
        return self._json(202, {'id': job.id})

    def log_message(self, fmt, *args):
        sys.stderr.write('%s - %s\n' % (self.address_string(), fmt % args))


def make_server(host='127.0.0.1', port=8080, web_root=None):
    global WEB_ROOT
    if web_root is not None:
        WEB_ROOT = Path(web_root)
    return ThreadingHTTPServer((host, port), Handler)


def main(argv=None):
    ap = argparse.ArgumentParser(description='Clipmint local server with paste-a-link downloads (loopback only).')
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=8080)
    ap.add_argument('--web', default=str(WEB_ROOT), help='folder to serve (default: ../web next to this script)')
    ap.add_argument('--no-open', action='store_true', help='do not open the browser')
    a = ap.parse_args(argv)
    if a.host not in ('127.0.0.1', 'localhost', '::1'):
        ap.error('--host must be a loopback address (127.0.0.1); the link downloader is local-only')
    clean_old()
    srv = make_server(a.host, a.port, a.web)
    url = f'http://{a.host}:{srv.server_address[1]}/index.html'
    print(f'Clipmint is running at {url}  (Ctrl+C to stop)', flush=True)
    if not a.no_open:
        import webbrowser
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == '__main__':
    main()
