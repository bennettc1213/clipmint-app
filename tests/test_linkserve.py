# Companion-server test with a stub yt-dlp (no live YouTube/Twitch — those bot-wall CI).
# Run from the repo root:  python3 tests/test_linkserve.py
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'scripts'))

FAKE_YTDLP = '''
import os, sys
args = sys.argv[1:]
out = args[args.index("-o") + 1]
print("CMINFO Fake Title|720|95", flush=True)
print("CMPROG  50.0%|0:03|1.00MiB/s|137", flush=True)
print("CMPROG 100.0%|00:00|1.00MiB/s|137", flush=True)
d = os.path.dirname(out)
os.makedirs(d, exist_ok=True)
f = os.path.join(d, "Fake Title [abc123].mp4")
with open(f, "wb") as fh:
    fh.write(b"fake-video-bytes")
print("CMFILE " + f, flush=True)
'''


class LinkserveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.web = root / 'web'
        cls.web.mkdir()
        (cls.web / 'index.html').write_text('hello clipmint', encoding='utf-8')
        fake = root / 'fake_yt_dlp.py'
        fake.write_text(FAKE_YTDLP, encoding='utf-8')
        os.environ['CLIPMINT_LINK_HOME'] = str(root / 'home')
        os.environ['CLIPMINT_YTDLP'] = f'"{sys.executable}" "{fake}"'
        os.environ['CLIPMINT_FFMPEG'] = 'ffmpeg-stub'
        import linkserve
        cls.mod = linkserve
        cls.srv = linkserve.make_server('127.0.0.1', 0, cls.web)
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', data=data, method=method,
                                       headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                return res.status, res.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_health_and_static(self):
        status, body = self.call('GET', '/api/health')
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)['links'])
        status, body = self.call('GET', '/index.html')
        self.assertEqual((status, body), (200, b'hello clipmint'))
        status, _ = self.call('GET', '/%2e%2e/linkserve.py')  # path traversal stays inside web/
        self.assertEqual(status, 404)

    def test_bad_url_rejected(self):
        status, body = self.call('POST', '/api/fetch-link', {'url': 'not a link', 'quality': '720'})
        self.assertEqual(status, 400)
        self.assertIn('https://', json.loads(body)['error'])

    def test_fetch_link_with_stub_ytdlp(self):
        status, body = self.call('POST', '/api/fetch-link',
                                 {'url': 'https://example.com/watch?v=abc', 'quality': '720'})
        self.assertEqual(status, 202)
        job_id = json.loads(body)['id']
        deadline = time.time() + 15
        state = {}
        while time.time() < deadline:
            status, body = self.call('GET', f'/api/fetch-link/{job_id}')
            self.assertEqual(status, 200)
            state = json.loads(body)
            if state['state'] != 'running':
                break
            time.sleep(0.2)
        self.assertEqual(state['state'], 'done', state)
        self.assertEqual(state['title'], 'Fake Title')
        status, body = self.call('GET', state['fileUrl'])
        self.assertEqual((status, body), (200, b'fake-video-bytes'))

    def test_helpers(self):
        self.assertTrue(self.mod.valid_url('https://www.youtube.com/watch?v=x'))
        self.assertFalse(self.mod.valid_url('ftp://example.com/x'))
        self.assertFalse(self.mod.valid_url('https://exa mple.com/x'))
        self.assertIn('private', self.mod.friendly_error('[youtube] abc: Private video').lower())
        self.assertIn('not a bot', self.mod.friendly_error('Sign in to confirm you\u2019re not a bot'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
