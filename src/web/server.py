"""Local HTTP Workbench Server for resume-contract (Zero-Config Beginner-Friendly Edition)."""
import base64
import json
import mimetypes
import re
import sys
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

REPO_ROOT = Path(__file__).resolve().parents[2]
STATIC_DIR = Path(__file__).resolve().parent / 'static'

sys.path.insert(0, str(REPO_ROOT / 'src' / 'llm'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'intel'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'workflow'))

from openai_client import LLMConfig, load_dotenv_into_environ  # noqa: E402
from jd_parser import extract_jd_from_image  # noqa: E402
from session_store import (  # noqa: E402
    APPLICATIONS_ROOT,
    create_application_stage0,
    get_application,
    list_applications,
    list_profiles,
    onboard_profile_files,
    revise_application_stage0,
    trigger_application_stage1_intel,
    trigger_application_stage2_kit,
)


def _decode_data_url_or_b64(raw_b64: str, default_mime: str = 'image/png') -> tuple[bytes, str]:
    s = (raw_b64 or '').strip()
    mime = default_mime
    if s.startswith('data:'):
        header, _, b64_part = s.partition(',')
        m = re.match(r'^data:([^;]+);base64$', header)
        if m:
            mime = m.group(1)
        s = b64_part
    return base64.b64decode(s), mime


class WorkbenchHandler(BaseHTTPRequestHandler):
    server_version = 'ResumeHelper/1.0'

    def log_message(self, fmt: str, *args):
        sys.stderr.write(f'[resume-helper] {self.command} {self.path} -> {fmt % args}\n')

    def _send_json(self, payload: dict, status: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, file_path: Path, download_name: str | None = None):
        if not file_path.exists() or not file_path.is_file():
            self._send_json({'error': '文件不存在'}, status=404)
            return
        data = file_path.read_bytes()
        ctype, _ = mimetypes.guess_type(str(file_path))
        if file_path.suffix.lower() in ('.md', '.txt'):
            ctype = 'text/plain; charset=utf-8'
        elif file_path.suffix.lower() == '.css':
            ctype = 'text/css; charset=utf-8'
        elif file_path.suffix.lower() == '.js':
            ctype = 'application/javascript; charset=utf-8'
        elif file_path.suffix.lower() == '.html':
            ctype = 'text/html; charset=utf-8'

        self.send_response(200)
        self.send_header('Content-Type', ctype or 'application/octet-stream')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-cache')
        if download_name:
            encoded = quote(download_name)
            self.send_header(
                'Content-Disposition',
                f"attachment; filename*=UTF-8''{encoded}",
            )
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get('Content-Length', '0') or '0')
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode('utf-8'))

    def do_GET(self):
        parsed = urlparse(self.path)
        route = unquote(parsed.path)
        query = parse_qs(parsed.query)

        try:
            if route in ('/', '/index.html'):
                self._send_file(STATIC_DIR / 'index.html')
                return

            if route.startswith('/static/'):
                rel = route[len('/static/'):]
                target = (STATIC_DIR / rel).resolve()
                if not str(target).startswith(str(STATIC_DIR.resolve())):
                    self._send_json({'error': '拒绝访问'}, status=403)
                    return
                self._send_file(target)
                return

            if route == '/api/status':
                load_dotenv_into_environ()
                self._send_json({
                    'profiles': list_profiles(),
                    'applications': list_applications(),
                })
                return

            if route == '/api/applications':
                self._send_json({'applications': list_applications()})
                return

            m_app = re.fullmatch(r'/api/applications/([^/]+)', route)
            if m_app:
                app_id = m_app.group(1)
                if '..' in app_id:
                    self._send_json({'error': '拒绝访问'}, status=403)
                    return
                self._send_json(get_application(app_id))
                return

            m_file = re.fullmatch(r'/api/applications/([^/]+)/files/([^/]+)', route)
            if m_file:
                app_id, fname = m_file.group(1), m_file.group(2)
                if '..' in app_id or '..' in fname:
                    self._send_json({'error': '拒绝访问'}, status=403)
                    return
                app_dir = (APPLICATIONS_ROOT / app_id).resolve()
                if not str(app_dir).startswith(str(APPLICATIONS_ROOT.resolve())) or not app_dir.exists():
                    self._send_json({'error': '找不到该岗位记录'}, status=404)
                    return

                if fname == 'render-1.png':
                    fpath = app_dir / 'qa' / 'render-1.png'
                else:
                    fpath = (app_dir / fname).resolve()
                    if not str(fpath).startswith(str(app_dir)):
                        self._send_json({'error': '拒绝访问'}, status=403)
                        return

                dl_name = None
                if query.get('download', ['0'])[0] == '1':
                    sess_p = app_dir / 'session.json'
                    if sess_p.exists():
                        s = json.loads(sess_p.read_text(encoding='utf-8'))
                        prefix = f'{s.get("company", "目标公司")}-{s.get("role", "目标岗位")}'
                    else:
                        prefix = app_id
                    if fname == 'resume.pdf':
                        dl_name = f'{prefix}-简历.pdf'
                    elif fname == 'intel.md':
                        dl_name = f'{prefix}-公司情况与面试评价.txt'
                    elif fname == 'emergency-kit.md':
                        dl_name = f'{prefix}-第一次面试急救包.txt'
                    else:
                        dl_name = fname

                self._send_file(fpath, download_name=dl_name)
                return

            self._send_json({'error': '找不到该页面'}, status=404)
        except FileNotFoundError:
            self._send_json({'error': '找不到对应的记录'}, status=404)
        except Exception as exc:
            traceback.print_exc()
            self._send_json({'error': str(exc)}, status=500)

    def do_POST(self):
        parsed = urlparse(self.path)
        route = unquote(parsed.path)

        try:
            body = self._read_json_body()

            if route == '/api/profiles/onboard':
                raw_files = body.get('files') or []
                decoded_files: list[tuple[str, bytes]] = []
                for f in raw_files:
                    raw_bytes, _ = _decode_data_url_or_b64(f.get('data_base64', ''))
                    decoded_files.append((f.get('name', 'resume.pdf'), raw_bytes))
                res = onboard_profile_files(
                    profile_id='me',
                    uploaded_files=decoded_files,
                    use_llm=True,
                )
                self._send_json({'ok': True, 'result': res, 'profiles': list_profiles()})
                return

            if route == '/api/jd/ocr':
                raw_b64 = body.get('image_base64') or ''
                if not raw_b64:
                    self._send_json({'error': '请先选择或粘贴一张截图'}, status=400)
                    return
                img_bytes, mime = _decode_data_url_or_b64(raw_b64, body.get('mime_type') or 'image/png')
                cfg = LLMConfig.try_from_env()
                extracted = extract_jd_from_image(img_bytes, mime_type=mime, config=cfg)
                self._send_json({'ok': True, **extracted})
                return

            if route == '/api/applications':
                jd_text = (body.get('jd_text') or '').strip()
                raw_b64 = body.get('image_base64') or ''
                img_bytes = None
                img_ext = '.png'
                company = (body.get('company') or '').strip()
                role = (body.get('role') or '').strip()

                if raw_b64:
                    img_bytes, mime = _decode_data_url_or_b64(raw_b64, body.get('mime_type') or 'image/png')
                    img_ext = '.jpg' if ('jpeg' in mime or 'jpg' in mime) else '.png'
                    if not jd_text:
                        cfg = LLMConfig.try_from_env()
                        ocr_res = extract_jd_from_image(img_bytes, mime_type=mime, config=cfg)
                        jd_text = ocr_res['jd_text']
                        if not company:
                            company = ocr_res.get('company', '')
                        if not role:
                            role = ocr_res.get('role', '')

                app_data = create_application_stage0(
                    jd_text=jd_text,
                    profile_id=body.get('profile_id'),
                    company_override=company,
                    role_override=role,
                    jd_image_bytes=img_bytes,
                    jd_image_ext=img_ext,
                )
                self._send_json(app_data)
                return

            m_rev = re.fullmatch(r'/api/applications/([^/]+)/revise', route)
            if m_rev:
                app_id = m_rev.group(1)
                if '..' in app_id:
                    self._send_json({'error': '拒绝访问'}, status=403)
                    return
                app_data = revise_application_stage0(
                    app_id=app_id,
                    instruction=body.get('instruction'),
                    edited_markdown=body.get('edited_markdown'),
                    auto_heal=True,
                )
                self._send_json(app_data)
                return

            m_s1 = re.fullmatch(r'/api/applications/([^/]+)/stage1-intel', route)
            if m_s1:
                app_id = m_s1.group(1)
                if '..' in app_id:
                    self._send_json({'error': '拒绝访问'}, status=403)
                    return
                app_data = trigger_application_stage1_intel(app_id=app_id, enable_opencli=True)
                self._send_json(app_data)
                return

            m_s2 = re.fullmatch(r'/api/applications/([^/]+)/stage2-kit', route)
            if m_s2:
                app_id = m_s2.group(1)
                if '..' in app_id:
                    self._send_json({'error': '拒绝访问'}, status=403)
                    return
                app_data = trigger_application_stage2_kit(app_id=app_id, auto_run_stage1_if_missing=True)
                self._send_json(app_data)
                return

            self._send_json({'error': '不支持的操作'}, status=404)
        except FileNotFoundError:
            self._send_json({'error': '找不到该岗位记录'}, status=404)
        except Exception as exc:
            traceback.print_exc()
            self._send_json({'error': str(exc)}, status=500)


def run_web_server(host: str = '127.0.0.1', port: int = 8765, open_browser: bool = False):
    load_dotenv_into_environ()
    server = ThreadingHTTPServer((host, port), WorkbenchHandler)
    url = f'http://{host}:{port}'
    print(f'[一岗一简历] 求职小助手网页已打开: {url}', flush=True)
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\n[一岗一简历] 正在关闭服务...')
    finally:
        server.server_close()


if __name__ == '__main__':
    run_web_server()
