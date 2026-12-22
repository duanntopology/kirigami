#!/usr/bin/env python3
"""Kirigami pop-up maker: local helper.

A browser page cannot start LightBurn or any other program by itself. This
small server runs on your own computer, serves the kirigami page and hands the
files the page makes to desktop apps:

    python3 kirigami_helper.py

then use the page at http://localhost:8112 and press "Send to LightBurn".
The hosted Bits to Atoms tools (the kirigami makers and hatchlab, on
duanntopology.github.io and inside bits-to-atoms.com) find it on this port too.

What it does and does not do
  - Listens on 127.0.0.1 only. Nothing on the network can reach it.
  - Takes .svg, .lbrn2 and .dxf text from the page and writes it into the
    "sent" folder next to this file. It never overwrites and never deletes.
  - Opens that file in an app from the fixed list below.
  - For LightBurn it uses LightBurn's own remote control (UDP 19840) with
    LOADFILE or IMPORT. It never sends START, so it cannot start a job, and
    never FORCELOAD, so LightBurn still asks before dropping unsaved work.

Python 3.8 or newer, standard library only.
"""
import argparse
import glob
import json
import os
import re
import socket
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ALLOWED_EXT = {'.svg', '.lbrn2', '.dxf'}
MAX_BYTES = 64 * 1024 * 1024
LB_SEND_PORT, LB_REPLY_PORT = 19840, 19841
PING_WAIT, LOAD_WAIT = 4.0, 20.0  # seconds to wait for LightBurn's answers
MAC, WIN = sys.platform == 'darwin', sys.platform.startswith('win')
# where the Bits to Atoms tools are hosted (the kirigami makers and hatchlab): those pages may use the helper too
HOSTED = ('https://duanntopology.github.io',)

# id -> label, where to look for it, which files it takes
APPS = [
    {'id': 'lightburn', 'name': 'LightBurn', 'ext': ['.lbrn2', '.svg', '.dxf'],
     'mac': ['/Applications/LightBurn.app', '~/Applications/LightBurn.app'],
     'win': [r'C:\Program Files\LightBurn\LightBurn.exe'],
     'linux': ['~/LightBurn/LightBurn', '~/.local/share/LightBurn/LightBurn', '/opt/LightBurn/LightBurn']},
    {'id': 'illustrator', 'name': 'Adobe Illustrator', 'ext': ['.svg', '.dxf'],
     'mac': ['/Applications/Adobe Illustrator*/Adobe Illustrator*.app'],
     'win': [r'C:\Program Files\Adobe\Adobe Illustrator*\Support Files\Contents\Windows\Illustrator.exe']},
    {'id': 'inkscape', 'name': 'Inkscape', 'ext': ['.svg', '.dxf'],
     'mac': ['/Applications/Inkscape.app', '~/Applications/Inkscape.app'],
     'win': [r'C:\Program Files\Inkscape\bin\inkscape.exe'],
     'linux': ['/usr/bin/inkscape', '/usr/local/bin/inkscape', '/snap/bin/inkscape']},
    {'id': 'xtool', 'name': 'xTool Creative Space', 'ext': ['.svg', '.dxf'],
     'mac': ['/Applications/xTool Creative Space.app', '/Applications/xTool Studio.app'],
     'win': [r'C:\Program Files\xTool Creative Space\xTool Creative Space.exe']},
    {'id': 'affinity', 'name': 'Affinity', 'ext': ['.svg', '.dxf'],
     'mac': ['/Applications/Affinity.app', '/Applications/Affinity Designer 2.app', '/Applications/Affinity Designer.app'],
     'win': [r'C:\Program Files\Affinity\Designer 2\Designer.exe']},
    {'id': 'silhouette', 'name': 'Silhouette Studio', 'ext': ['.svg', '.dxf'],
     'mac': ['/Applications/Silhouette Studio.app'],
     'win': [r'C:\Program Files\Silhouette America\Silhouette Studio\Silhouette Studio.exe']},
    {'id': 'default', 'name': 'The default app for this file type', 'ext': ['.svg', '.dxf', '.lbrn2'], 'always': True},
    {'id': 'folder', 'name': 'Show the file in its folder', 'ext': ['.svg', '.dxf', '.lbrn2'], 'always': True},
]


def find_app(app):
    """Path of an installed app, or None."""
    key = 'mac' if MAC else 'win' if WIN else 'linux'
    for pattern in app.get(key, []):
        hits = sorted(glob.glob(os.path.expanduser(pattern)))
        if hits:
            return hits[-1]
    return None


def app_list():
    out = []
    for app in APPS:
        path = None if app.get('always') else find_app(app)
        if app.get('always') or path:
            out.append({'id': app['id'], 'name': app['name'], 'ext': app['ext']})
    return out


def safe_name(name):
    """A plain file name with an allowed extension, or None."""
    name = os.path.basename(str(name).replace('\\', '/'))
    stem, ext = os.path.splitext(name)
    ext = ext.lower()
    if ext not in ALLOWED_EXT:
        return None
    stem = re.sub(r'[^A-Za-z0-9_.-]+', '_', stem).strip('._')[:120] or 'kirigami'
    return stem + ext


def free_path(folder, name):
    """Never overwrite: bump the _vN part of the name, or add one."""
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(name)
    m = re.search(r'_v(\d+)(?=_|$)', stem)
    n = int(m.group(1)) if m else 1
    while True:
        n += 1
        cand = (stem[:m.start()] + '_v%d' % n + stem[m.end():]) if m else '%s_v%d' % (stem, n)
        path = os.path.join(folder, cand + ext)
        if not os.path.exists(path):
            return path


def lightburn_udp(message, timeout=2.0):
    """Send one remote-control command. Returns LightBurn's reply ('OK', '!', '?') or None."""
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            rx.bind(('127.0.0.1', LB_REPLY_PORT))
        except OSError:
            rx.bind(('0.0.0.0', LB_REPLY_PORT))
        rx.settimeout(timeout)
        tx.sendto(message.encode('utf-8'), ('127.0.0.1', LB_SEND_PORT))
        data, _ = rx.recvfrom(1024)
        return data.decode('utf-8', 'replace').strip()
    except (socket.timeout, OSError):
        return None
    finally:
        rx.close()
        tx.close()


def process_running(name):
    try:
        if WIN:
            out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq %s.exe' % name], capture_output=True, text=True, timeout=5).stdout
            return name.lower() in out.lower()
        return subprocess.run(['pgrep', '-x', name], capture_output=True, timeout=5).returncode == 0
    except Exception:
        return False


def launch(app_path, file_path):
    if MAC:
        subprocess.run(['open', '-a', app_path, file_path], check=True, timeout=20)
    else:
        subprocess.Popen([app_path, file_path])


def open_default(file_path):
    if MAC:
        subprocess.run(['open', file_path], check=True, timeout=20)
    elif WIN:
        os.startfile(file_path)  # noqa: only exists on Windows
    else:
        subprocess.Popen(['xdg-open', file_path])


def reveal(file_path):
    if MAC:
        subprocess.run(['open', '-R', file_path], check=True, timeout=20)
    elif WIN:
        subprocess.Popen(['explorer', '/select,', file_path])
    else:
        subprocess.Popen(['xdg-open', os.path.dirname(file_path)])


def send_to_lightburn(path, add):
    """Open (LOADFILE) or add (IMPORT) a file in LightBurn. Returns a sentence for the page."""
    app_path = find_app(APPS[0])
    if not app_path:
        raise RuntimeError('LightBurn was not found on this computer.')
    name = os.path.basename(path)
    if not process_running('LightBurn'):
        launch(app_path, path)
        return 'Started LightBurn with %s.' % name
    # LightBurn's replies carry no id, so ask one thing at a time and wait for each answer.
    # PING first: it says whether LightBurn is listening and free of dialogs.
    ping = lightburn_udp('PING', PING_WAIT)
    if ping == '!':
        raise RuntimeError('LightBurn has a dialog open. Close it and send again.')
    if ping is None:
        # an older LightBurn, or one that is busy: hand the file over the ordinary way
        launch(app_path, path)
        return 'LightBurn did not answer its remote control, so %s was handed to it as a file. Check LightBurn.' % name
    command = 'IMPORT' if add else 'LOADFILE'
    # LightBurn 1.7 takes 2 to 3 seconds to confirm a load, so wait well past that
    reply = lightburn_udp('%s:%s' % (command, path), LOAD_WAIT)
    if reply == '!':
        raise RuntimeError('LightBurn refused the file. Close any dialog that is open in LightBurn and send again.')
    if reply == '?':
        if add:
            raise RuntimeError('This LightBurn version cannot add to an open project by remote control (LightBurn 1.7 cannot). '
                               'Untick "Add to the project already open in LightBurn" and send again, or use File > Import in LightBurn on %s' % path)
        raise RuntimeError('LightBurn did not understand the command.')
    bring_forward(app_path)
    if reply is None:
        return 'Sent %s to LightBurn, but it did not confirm. Check LightBurn.' % name
    return ('Added %s to the open LightBurn project.' if add else 'Opened %s in LightBurn.') % name


def bring_forward(app_path):
    """Show the app the file went to. Only on macOS; elsewhere the user switches to it."""
    if MAC:
        try:
            subprocess.run(['open', '-a', app_path], timeout=10)
        except Exception:
            pass


class Handler(BaseHTTPRequestHandler):
    server_version = 'KirigamiHelper/1'
    protocol_version = 'HTTP/1.1'

    # ---- checks ----
    def host_ok(self):
        host = (self.headers.get('Host') or '').lower()
        port = self.server.server_address[1]
        return host in ('localhost:%d' % port, '127.0.0.1:%d' % port, '[::1]:%d' % port)

    def origin_allowed(self):
        origin = self.headers.get('Origin')
        if origin is None:
            return None
        return origin if origin in self.server.origins else False

    # ---- replies ----
    def reply(self, code, body, ctype='application/json; charset=utf-8', extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode('utf-8')
        elif isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        origin = self.origin_allowed()
        if origin:
            self.send_header('Access-Control-Allow-Origin', origin)
            self.send_header('Vary', 'Origin')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def do_OPTIONS(self):
        if not self.host_ok() or not self.origin_allowed():
            return self.reply(403, {'ok': False, 'error': 'This page is not allowed to use the helper.'})
        self.reply(204, b'', extra={
            'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
            'Access-Control-Allow-Headers': 'Content-Type',
            'Access-Control-Allow-Private-Network': 'true',
            'Access-Control-Max-Age': '600'})

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.host_ok():
            return self.reply(403, {'ok': False, 'error': 'Open the page at http://localhost:%d' % self.server.server_address[1]})
        path = self.path.split('?', 1)[0]
        if path == '/api/status':
            if self.origin_allowed() is False:
                return self.reply(403, {'ok': False, 'error': 'This page is not allowed to use the helper.'})
            return self.reply(200, {'ok': True, 'helper': 1, 'apps': app_list(), 'outbox': self.server.outbox})
        if path in ('/', '/index.html'):
            return self.send_file(os.path.join(HERE, 'index.html'), 'text/html; charset=utf-8')
        if path == '/tools/nav.js':      # the Bits to Atoms tools bar, from the folder next to this one
            return self.send_file(os.path.join(HERE, '..', 'experimental-tools', 'nav.js'), 'text/javascript; charset=utf-8')
        if path in ('/object', '/object.html'):
            return self.send_file(os.path.join(HERE, 'object.html'), 'text/html; charset=utf-8')
        m = re.fullmatch(r'/(test|models)/([A-Za-z0-9_-]+\.3mf)', path)
        if m:
            return self.send_file(os.path.join(HERE, m.group(1), m.group(2)), 'model/3mf')
        self.reply(404, 'Not found', 'text/plain; charset=utf-8')

    def send_file(self, path, ctype):
        try:
            with open(path, 'rb') as f:
                data = f.read()
        except OSError:
            return self.reply(404, 'Not found', 'text/plain; charset=utf-8')
        self.reply(200, data, ctype)

    def do_POST(self):
        if not self.host_ok() or not self.origin_allowed():
            return self.reply(403, {'ok': False, 'error': 'This page is not allowed to use the helper.'})
        if self.path.split('?', 1)[0] != '/api/send':
            return self.reply(404, {'ok': False, 'error': 'Not found'})
        if not (self.headers.get('Content-Type') or '').lower().startswith('application/json'):
            return self.reply(415, {'ok': False, 'error': 'Send JSON.'})
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BYTES:
            return self.reply(413, {'ok': False, 'error': 'The file is empty or too large.'})
        try:
            req = json.loads(self.rfile.read(length).decode('utf-8'))
            app_id, text = req['app'], req['text']
            name = safe_name(req['name'])
            add = bool(req.get('add'))
            if not isinstance(text, str) or not text:
                raise ValueError('empty file')
        except Exception:
            return self.reply(400, {'ok': False, 'error': 'The request was not understood.'})
        app = next((a for a in APPS if a['id'] == app_id), None)
        if not app or not name:
            return self.reply(400, {'ok': False, 'error': 'Unknown app or file type.'})
        if os.path.splitext(name)[1] not in app['ext']:
            return self.reply(400, {'ok': False, 'error': '%s does not take %s files.' % (app['name'], os.path.splitext(name)[1])})
        try:
            with self.server.lock:
                os.makedirs(self.server.outbox, exist_ok=True)
                path = free_path(self.server.outbox, name)
                with open(path, 'x', encoding='utf-8', newline='\n') as f:
                    f.write(text)
                if app_id == 'lightburn':
                    message = send_to_lightburn(path, add)
                elif app_id == 'default':
                    open_default(path)
                    message = 'Opened %s in its default app.' % os.path.basename(path)
                elif app_id == 'folder':
                    reveal(path)
                    message = 'Saved %s and showed it in its folder.' % os.path.basename(path)
                else:
                    app_path = find_app(app)
                    if not app_path:
                        raise RuntimeError('%s was not found on this computer.' % app['name'])
                    launch(app_path, path)
                    message = 'Opened %s in %s.' % (os.path.basename(path), app['name'])
        except Exception as err:  # the page shows this sentence
            print('send failed:', err, flush=True)
            return self.reply(500, {'ok': False, 'error': str(err)})
        print('sent', path, '->', app_id, flush=True)
        self.reply(200, {'ok': True, 'path': path, 'message': message})

    def log_message(self, fmt, *args):
        pass


def main():
    ap = argparse.ArgumentParser(description='Local helper for the kirigami pop-up maker.')
    ap.add_argument('--port', type=int, default=8112)
    ap.add_argument('--out', default=os.path.join(HERE, 'sent'), help='folder for the files it hands to apps')
    ap.add_argument('--allow-origin', action='append', default=[], metavar='URL',
                    help='also let a copy of the page hosted at this origin use the helper, e.g. https://name.github.io')
    ap.add_argument('--no-browser', action='store_true', help='do not open the page in the browser')
    args = ap.parse_args()

    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.daemon_threads = True
    server.outbox = os.path.abspath(os.path.expanduser(args.out))
    server.lock = threading.Lock()
    server.origins = {'http://localhost:%d' % args.port, 'http://127.0.0.1:%d' % args.port}
    server.origins.update(HOSTED)
    server.origins.update(o.rstrip('/') for o in args.allow_origin)
    url = 'http://localhost:%d' % args.port
    print('Kirigami pop-up maker: %s' % url)
    print('Files it sends are kept in %s' % server.outbox)
    print('Ctrl-C stops it.', flush=True)
    if not args.no_browser:
        threading.Timer(0.4, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()


if __name__ == '__main__':
    main()
