# -*- coding: utf-8 -*-
"""Design Fanxi 桌面版入口（macOS / Windows）。

结构：本地 HTTP 服务（原 server.py，随机空闲端口，只监听 127.0.0.1）+ 系统 WebView 窗口（pywebview：
macOS 用 WKWebView，Windows 用 WebView2）。前端页面与网页版完全同一份。

桌面版额外提供给页面的原生能力（window.pywebview.api）：
  pick_folders()  系统文件夹选择框
  reveal(id)      在访达 / 资源管理器中显示素材原文件
  open_folder(p)  打开已添加的素材文件夹
开发时运行：desktop/.venv/bin/python desktop/main.py
"""

import os
import subprocess
import sys
import threading
import traceback

FROZEN = bool(getattr(sys, "frozen", False))
if not FROZEN:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import paths  # noqa: E402  —— 先定数据目录，日志要写进去

LOG_DIR = os.path.join(paths.DATA_DIR, "logs")
os.makedirs(LOG_DIR, exist_ok=True)
LOG_PATH = os.path.join(LOG_DIR, "app.log")

if FROZEN:
    # 窗口程序没有控制台：Windows 下 sys.stdout 是 None，print 会直接崩。统一写日志文件。
    _log = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = _log

import webview  # noqa: E402

APP_NAME = "Design Fanxi"
VERSION = "1.0.0"

LOADING_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;background:#17181c;
color:#8a8d95;font:14px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.l{width:46px;height:46px;border-radius:12px;background:linear-gradient(135deg,#4f7cff,#8f6bff);
color:#fff;display:flex;align-items:center;justify-content:center;font-weight:600;margin:0 auto 16px}
</style></head><body><div><div class="l">DV</div><div id="m">正在加载解析引擎…</div></div></body></html>"""


def _single_instance_lock():
    """同一数据目录只允许一个实例（两个进程同时写 SQLite / 缩略图会互相踩）"""
    lock_path = os.path.join(paths.DATA_DIR, ".lock")
    f = open(lock_path, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


class Api:
    """暴露给页面 JS 的原生能力。方法名即 JS 里 window.pywebview.api.<name>"""

    def __init__(self):
        self.window = None

    def pick_folders(self):
        kind = getattr(webview, "FileDialog", None)
        kind = kind.FOLDER if kind else webview.FOLDER_DIALOG
        res = self.window.create_file_dialog(kind, allow_multiple=True)
        return list(res or [])

    def reveal(self, asset_id):
        import server
        a = server.store.by_id(asset_id)
        p = a and a.get("path")
        if not p or not os.path.exists(p):
            return False
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", p])
        elif os.name == "nt":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(p)])
        return True

    def open_folder(self, path):
        """在访达 / 资源管理器中打开素材文件夹（只允许已添加的目录或库里图片所在的文件夹）"""
        import config
        import server
        path = os.path.normpath(path or "")
        roots = [os.path.normpath(r) for r in config.library()["roots"]]
        roots.append(os.path.normpath(paths.CREATE_DIR))
        if path == roots[-1]:
            os.makedirs(path, exist_ok=True)
        ok = any(path == r or path.startswith(r + os.sep) for r in roots) or \
            any(os.path.normpath(a.get("folder") or "") == path for a in server.store.all())
        if not ok or not os.path.isdir(path):
            return False
        if sys.platform == "darwin":
            subprocess.Popen(["open", path])
        elif os.name == "nt":
            subprocess.Popen(["explorer", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True

    def reveal_file(self, path):
        """在访达中显示创作工作台生成的作品（只允许作品目录里的文件）"""
        path = os.path.normpath(path or "")
        base = os.path.realpath(paths.CREATE_DIR) + os.sep
        if not os.path.realpath(path).startswith(base) or not os.path.isfile(path):
            return False
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        elif os.name == "nt":
            subprocess.Popen(["explorer", "/select,", path])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path)])
        return True

    def version(self):
        return {"version": VERSION, "data_dir": paths.DATA_DIR, "log": LOG_PATH}


def _boot(window):
    """窗口出来后再加载重模块（ONNX 模型约 1~2 秒），避免启动时白屏没反应"""
    try:
        import server
        srv = server.serve(port=0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.PORT}/"
        print(f"[{APP_NAME} {VERSION}] {url}  数据目录 {paths.DATA_DIR}  CLIP {server.clip.backend}")
        window.load_url(url)
    except Exception:
        err = traceback.format_exc()
        print(err)
        window.evaluate_js(
            "document.getElementById('m').innerText = %r" % ("启动失败，日志：" + LOG_PATH + "\n\n" + err[-600:]))


def main():
    lock = _single_instance_lock()
    api = Api()
    if lock is None:
        webview.create_window(APP_NAME, html=LOADING_HTML.replace("正在加载解析引擎…", f"{APP_NAME} 已经在运行了"),
                              width=420, height=260)
        webview.start()
        return
    window = webview.create_window(
        APP_NAME, html=LOADING_HTML, js_api=api,
        width=1360, height=860, min_size=(820, 560),
        background_color="#17181c", text_select=True)
    api.window = window
    # private_mode=False：保留 localStorage 等（目前未用，留给以后的界面偏好）
    webview.start(_boot, window, private_mode=False,
                  storage_path=os.path.join(paths.DATA_DIR, "webview"))


if __name__ == "__main__":
    main()
