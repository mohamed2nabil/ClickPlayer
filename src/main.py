"""Click Pixel Player webview entry point."""

import os
import sys
import ctypes
import socket
import threading
import json
import logging
import re
import time
import urllib.parse
from pathlib import Path
import webview
import shutil
import tempfile

# Add src folder to sys.path to allow importing content_parser when invoked from project root or test suite
sys.path.append(os.path.abspath(os.path.dirname(__file__)))
from content_parser import PlaybackSession, parse_launch_url, build_player_config

# ضبط الـ AppUserModelID على ويندوز لضمان تجميع الأيقونات في شريط المهام بشكل صحيح
if sys.platform == "win32":
    try:
        myappid = "clickpixel.clickpixelplayer.1.0"
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
    except Exception:
        pass

# إجبار pythonnet على استخدام .NET Framework لتجنب طلب مفسر CoreCLR على أجهزة العملاء
os.environ.setdefault("PYTHONNET_RUNTIME", "netfx")

SINGLE_INSTANCE_PORT = 48921
WDA_EXCLUDEFROMCAPTURE = 17

protection_checked = threading.Event()
protection_applied = False

logger = logging.getLogger(__name__)

# كاش داخلي للـ index لتجنب تكرار القراءة من القرص
_INDEX_CACHE: dict | None = None



_window_ref = None
_pending_config = None


class PlayerApi:
    def __init__(self, session_or_config) -> None:
        if isinstance(session_or_config, dict):
            self._config = session_or_config
            self._session = None
        else:
            self._config = None
            self._session = session_or_config
        self._window = None

    def set_window(self, window) -> None:
        self._window = window

    def get_config(self) -> dict:
        global protection_applied, _pending_config
        
        cfg = self._config
        if _pending_config is not None:
            cfg = _pending_config
            _pending_config = None
            self._config = cfg
        elif cfg is None and self._session is not None:
            # Perform heavy dynamic config loading and HLS transcoding here
            # Since get_config is called by webview JS, it runs in a background thread
            # so the main window opens instantly!
            try:
                self._config = build_player_config(self._session)
                cfg = self._config
            except Exception as e:
                logger.exception("Error building player configuration: %s", e)
                cfg = {
                    "title": "Error - ClickPlayer",
                    "error": f"Failed to build player config: {e}",
                    "sources": [],
                }
                self._config = cfg

        if "error" in cfg:
            return cfg

        if sys.platform == "win32":
            logger.info("Waiting for anti-screen-capture verification...")
            if not protection_checked.wait(timeout=5.0):
                logger.error("Anti-screen-capture verification timeout.")
                return {
                    "title": "Error - ClickPlayer",
                    "error": "فشل تطبيق حماية منع تصوير الشاشة (انتهت مهلة الانتظار).",
                    "sources": [],
                }
            if not protection_applied:
                logger.error("Anti-screen-capture failed to apply. Blocking configuration.")
                return {
                    "title": "Error - ClickPlayer",
                    "error": "فشل تطبيق حماية منع تصوير الشاشة. لا يمكن تشغيل الفيديو لدواعي أمنية.",
                    "sources": [],
                }
        return cfg

    def close_app(self) -> None:
        if self._window:
            logger.info("close_app called from JS. Destroying window...")
            self._window.destroy()

    def toggle_fullscreen(self) -> None:
        if self._window:
            self._window.toggle_fullscreen()

    def log(self, message: str) -> None:
        try:
            logger.info("[JS Log] %s", message)
            encoding = sys.stdout.encoding if (sys.stdout and sys.stdout.encoding) else 'utf-8'
            safe_msg = message.encode(encoding, errors='replace').decode(encoding)
            print(f"[JS Log] {safe_msg}", flush=True)
            # Append to a file for diagnostics
            with open("js_console.log", "a", encoding="utf-8") as f:
                f.write(f"{safe_msg}\n")
        except Exception:
            pass


def handle_single_instance() -> None:
    """إذا كانت هناك نسخة أخرى تعمل، يتم إرسال الرابط وإغلاق العملية الحالية."""
    url = sys.argv[1] if len(sys.argv) > 1 else "FOCUS"
    try:
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        client.settimeout(2.0)
        client.connect(('127.0.0.1', SINGLE_INSTANCE_PORT))
        client.sendall(url.encode('utf-8'))
        client.close()
        sys.exit(0)
    except OSError as e:
        logger.info("No existing instance found or failed to connect: %s", e)
        pass


def run_single_instance_server() -> None:
    """تشغيل خادم محلي للاستماع للروابط القادمة من نسخ تشغيل أخرى."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(('127.0.0.1', SINGLE_INSTANCE_PORT))
        server.listen(5)
    except OSError as e:
        logger.error("Failed to bind single instance server: %s", e)
        return

    def listen_loop():
        global _window_ref, _pending_config
        while True:
            try:
                conn, addr = server.accept()
                data = conn.recv(4096).decode('utf-8')
                conn.close()
                if data:
                    if data == "FOCUS":
                        if _window_ref:
                            _window_ref.restore()
                    else:
                        session = parse_launch_url(data)
                        config = build_player_config(session)
                        if _window_ref:
                            js_code = f"if (window.configurePlayer) {{ configurePlayer({json.dumps(config)}); }}"
                            _window_ref.evaluate_js(js_code)
                            _window_ref.restore()
                        else:
                            _pending_config = config
            except Exception as e:
                logger.error("Error in single-instance socket server: %s", e)

    t = threading.Thread(target=listen_loop, daemon=True)
    t.start()





def get_bundle_dir() -> Path:
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)

    file_parent = Path(__file__).resolve().parent
    if (file_parent / "assets").exists():
        return file_parent
    if (file_parent.parent / "assets").exists():
        return file_parent.parent

    return Path(sys.argv[0]).resolve().parent


def resolve_index_path() -> Path:
    app_dir = Path(sys.argv[0]).resolve().parent
    bundle_dir = get_bundle_dir()
    candidates = [
        app_dir / "index.txt",
        app_dir / "assets" / "index.txt",
        bundle_dir / "index.txt",
        bundle_dir / "assets" / "index.txt",
        Path.cwd() / "index.txt",
        Path.cwd() / "assets" / "index.txt",
    ]

    for candidate in candidates:
        if candidate.exists():
            return candidate

    return app_dir / "index.txt"


def resolve_asset_path(filename: str) -> Path:
    app_dir = Path(sys.argv[0]).resolve().parent
    bundle_dir = get_bundle_dir()
    candidates = [
        bundle_dir / "assets" / filename,
        bundle_dir / filename,
        app_dir / "assets" / filename,
        app_dir / filename,
        Path.cwd() / "assets" / filename,
        Path.cwd() / filename,
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    return (app_dir / "assets" / filename).resolve()


def load_index_data() -> dict | None:
    global _INDEX_CACHE
    if _INDEX_CACHE is not None:
        return _INDEX_CACHE

    path = resolve_index_path()
    if not path.exists():
        logger.warning("index.txt was not found at %s", path)
        return None

    try:
        _INDEX_CACHE = json.loads(path.read_text(encoding="utf-8"))
        return _INDEX_CACHE
    except Exception as exc:
        logger.error("Failed to read index.txt: %s", exc)
        return None



def native_hwnds(window: webview.Window) -> list[int]:
    native = window.native
    handles: list[int] = []

    for candidate in (
        native,
        getattr(native, "Handle", None),
        getattr(native, "hwnd", None),
        getattr(native, "_hwnd", None),
    ):
        if candidate is None:
            continue
        try:
            if hasattr(candidate, "ToInt64"):
                handles.append(int(candidate.ToInt64()))
            else:
                handles.append(int(candidate))
        except (TypeError, ValueError):
            continue

    return list(dict.fromkeys(handle for handle in handles if handle))


def _apply_webview2_pdf_settings(core_webview2):
    try:
        from Microsoft.Web.WebView2.Core import CoreWebView2PdfToolbarItems
        settings = core_webview2.Settings
        settings.HiddenPdfToolbarItems = (
            CoreWebView2PdfToolbarItems.Save | 
            CoreWebView2PdfToolbarItems.SaveAs | 
            CoreWebView2PdfToolbarItems.Print
        )
        logger.info("WebView2 PDF toolbar buttons hidden successfully.")
    except Exception as e:
        logger.error("Error setting HiddenPdfToolbarItems: %s", e)


def on_loaded(window: webview.Window) -> None:
    global protection_applied
    attempts = 0
    while window.native is None and attempts < 10:
        time.sleep(0.05)
        attempts += 1

    time.sleep(0.05)

    applied = False
    if sys.platform == "win32":
        try:
            from core.security import apply_anti_capture
            for hwnd in native_hwnds(window):
                if apply_anti_capture(hwnd):
                    applied = True
                    break
            
            # Configure WebView2 Settings for PDF protection
            browser_form = window.native
            if hasattr(browser_form, 'webview'):
                webview_control = browser_form.webview
                core_webview2 = webview_control.CoreWebView2
                if core_webview2 is not None:
                    _apply_webview2_pdf_settings(core_webview2)
                else:
                    def on_init_completed(sender, args):
                        if args.IsSuccess:
                            _apply_webview2_pdf_settings(sender.CoreWebView2)
                    webview_control.CoreWebView2InitializationCompleted += on_init_completed
        except Exception as e:
            logger.error("Exception applying anti-capture/PDF settings: %s", e)
    else:
        applied = True

    protection_applied = applied
    protection_checked.set()
secure_cache_dir = os.path.join(tempfile.gettempdir(), 'ClickPlayer_SecureCache')

def apply_security_patches():
    """إغلاق ثغرات بيئة التطوير ومنع حقن أوامر للـ WebView2"""
    env_vars_to_block = [
        'WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS',
        'WEBVIEW2_USER_DATA_FOLDER'
    ]
    for var in env_vars_to_block:
        if var in os.environ:
            del os.environ[var]
            
    # إجبار المتصفح على غلق أدوات المطورين ومنع استخدام برامج الـ Sniffing زي Fiddler
    os.environ['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = '--disable-dev-tools --no-proxy-server --disable-logging'

def main() -> None:
    global _window_ref
    apply_security_patches()
    handle_single_instance()
    run_single_instance_server()

    # Block all file downloads to secure PDF
    webview.settings['ALLOW_DOWNLOADS'] = False

    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
        ],
    )

    if sys.platform == "win32":
        try:
            from core.security import register_url_scheme
            if sys.argv[0].lower().endswith(".exe"):
                exe_path = os.path.abspath(sys.argv[0])
            else:
                main_py = os.path.abspath(sys.argv[0])
                exe_path = f'{sys.executable}" "{main_py}'
            register_url_scheme(exe_path)
        except Exception as e:
            logger.error("Failed to register URL scheme on startup: %s", e)

    player_path = resolve_asset_path("player.html")
    icon_path = resolve_asset_path("icon_taskBar.ico")
    session = parse_launch_url(sys.argv[1]) if len(sys.argv) > 1 else PlaybackSession()

    api = PlayerApi(session)

# مسار الكاش المؤقت الآمن
secure_cache_dir = os.path.join(tempfile.gettempdir(), 'ClickPlayer_SecureCache')

def apply_security_patches():
    """إغلاق ثغرات بيئة التطوير ومنع حقن أوامر للـ WebView2"""
    env_vars_to_block = [
        'WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS',
        'WEBVIEW2_USER_DATA_FOLDER'
    ]
    for var in env_vars_to_block:
        if var in os.environ:
            del os.environ[var]
            
    # إجبار المتصفح على غلق أدوات المطورين ومنع الـ Sniffing
    os.environ['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = '--disable-dev-tools --no-proxy-server --disable-logging'
    
    # إجبار متصفح الويندوز على استخدام الكاش المؤقت بتاعنا
    os.environ['WEBVIEW2_USER_DATA_FOLDER'] = secure_cache_dir


def main() -> None:
    global _window_ref
    
    # تطبيق الحماية وتجهيز الكاش أول حاجة قبل إنشاء النافذة
    apply_security_patches()
    handle_single_instance()
    run_single_instance_server()

    # Block all file downloads to secure PDF
    webview.settings['ALLOW_DOWNLOADS'] = False

    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
        ],
    )

    if sys.platform == "win32":
        try:
            from core.security import register_url_scheme
            if sys.argv[0].lower().endswith(".exe"):
                exe_path = os.path.abspath(sys.argv[0])
            else:
                main_py = os.path.abspath(sys.argv[0])
                exe_path = f'{sys.executable}" "{main_py}'
            register_url_scheme(exe_path)
        except Exception as e:
            logger.error("Failed to register URL scheme on startup: %s", e)

    player_path = resolve_asset_path("player.html")
    icon_path = resolve_asset_path("icon_taskBar.ico")
    session = parse_launch_url(sys.argv[1]) if len(sys.argv) > 1 else PlaybackSession()

    api = PlayerApi(session)

    window = webview.create_window(
        "ClickPlayer",
        str(player_path),
        js_api=api,
        width=1200,
        height=720,
        min_size=(640, 360),
    )
    _window_ref = window
    api.set_window(window)

    if hasattr(window, 'icon'):
        window.icon = str(icon_path)

    # تشغيل المتصفح بوضع الخصوصية (private_mode) فقط
    webview.start(
        on_loaded, 
        window, 
        icon=str(icon_path), 
        debug=False, 
        http_server=True,
        private_mode=True
    )

    # مسح الكاش بالكامل بعد ما البرنامج يقفل
    try:
        if os.path.exists(secure_cache_dir):
            shutil.rmtree(secure_cache_dir, ignore_errors=True)
            logger.info("تم تدمير ملفات الكاش المؤقتة بنجاح!")
    except Exception as e:
        logger.error("حدث خطأ أثناء مسح الكاش: %s", e)

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        logger.exception("Unhandled exception in main: %s", exc)