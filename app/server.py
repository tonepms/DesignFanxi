# -*- coding: utf-8 -*-
"""Design Fanxi — 本地设计素材管理器
启动: python3 server.py [--port 8111] [素材目录1] [素材目录2] ...
数据目录见 paths.py（开发模式仍是 ../data）
"""

import base64
import hashlib
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import config  # noqa: E402
import paths  # noqa: E402,F401
from paths import DATA_DIR, THUMB_DIR, STATIC_DIR, DB_PATH  # noqa: E402,F401
from analyzer import ClipAnalyzer, analyze_image  # noqa: E402
from store import Store  # noqa: E402
import websearch  # noqa: E402
import llm_client  # noqa: E402
import vlm_client  # noqa: E402
import imagegen  # noqa: E402
from paths import CREATE_DIR  # noqa: E402

Image.MAX_IMAGE_PIXELS = 200_000_000   # 超长详情页像素很多，放宽 PIL 的炸弹保护上限

store = Store(DB_PATH)
PORT = 8111

print("加载 CLIP 引擎...")
clip = ClipAnalyzer()
print(f"CLIP 后端: {clip.backend}")

REINDEX_LOCK = threading.Lock()
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
MIN_SIDE = 160          # 短边小于这个的多半是图标/头像/表情，下载目录里一大堆，不入库
VLM_WORKERS = 8         # 识图接口并发数（网络等待为主；豆包关思考后单张约 3.5 秒）

STATUS = {"scanning": False, "progress": "", "roots": [], "last": "",
          "ai_ok": 0, "ai_fail": 0, "ai_error": ""}


# ---------------------------------------------------------------- 解析流水线

def make_thumb(path, im, max_size=420):
    t = im.convert("RGB")
    t.thumbnail((max_size, max_size))
    # 按原图路径哈希命名：重扫同一张图会覆盖旧缩略图，不会越积越多
    tpath = os.path.join(THUMB_DIR, hashlib.sha1(path.encode("utf-8")).hexdigest()[:20] + ".jpg")
    t.save(tpath, "JPEG", quality=82)
    return tpath, t.size[0], t.size[1]


def _ai_analyze(im, filename=""):
    """识图模型分析；未配置返回 (None, "")，失败返回 (None, 错误信息)。失败自动重试一次。"""
    if not vlm_client.configured():
        return None, ""
    err = ""
    for attempt in range(2):
        try:
            return vlm_client.analyze(im, filename=filename, size=im.size), ""
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:160]}"
            time.sleep(1.0 * (attempt + 1))
    return None, err


def _classify(im, filename, vec, use_vlm=True):
    """返回 (clip_dim, ai)。识图模型优先，失败/未配置回退 CLIP（并记录原因）。
    use_vlm=False（设置里关了「新图自动识图」）时只用 CLIP，之后可手动识图整理。"""
    ai, err = _ai_analyze(im, filename) if use_vlm else (None, "")
    if ai:
        STATUS["ai_ok"] += 1
        ai["engine"] = "vlm"
        return vlm_client.dims_of(ai), ai
    if err:
        STATUS["ai_fail"] += 1
        STATUS["ai_error"] = err
    cd = (clip.classify(im, vec=vec) or None) if clip.available else None
    return cd, ({"engine": "clip", "error": err} if err else {"engine": "clip"})


def _index_one(fp, use_vlm=True):
    st = os.stat(fp)
    old = store.by_path(fp)
    if old and old["mtime"] == st.st_mtime and old["clip_vec"]:
        ai_old = _loads(old.get("ai")) or {}
        # 文件没变；除非「之前只有 CLIP、现在配置了识图模型」，否则跳过
        if ai_old.get("engine") == "vlm" or not vlm_client.configured() or not use_vlm:
            return "skip"
    im = Image.open(fp)
    im.load()
    if min(im.size) < MIN_SIDE:
        return "small"
    rgb = im.convert("RGB")
    thumb, tw, th = make_thumb(fp, rgb)
    metrics = analyze_image(rgb)
    vec = clip.embed(rgb) if clip.available else None
    clip_dim, ai = _classify(rgb, os.path.basename(fp), vec, use_vlm)
    vec_blob = np.asarray(vec, dtype="<f4").tobytes() if vec else None
    store.upsert((
        fp, os.path.basename(fp), os.path.dirname(fp), thumb, tw, th,
        json.dumps(metrics["colors"]), json.dumps(metrics["color_language"]),
        json.dumps(metrics["gradient"]), json.dumps(metrics["composition"]),
        json.dumps(clip_dim, ensure_ascii=False) if clip_dim else None,
        json.dumps(_auto_tags(metrics, clip_dim), ensure_ascii=False),
        vec_blob, st.st_mtime, st.st_size, time.time(),
        json.dumps(ai, ensure_ascii=False) if ai else None,
        _file_ctime(st),
    ))
    _invalidate_vectors()
    return "new"


def _collect(roots, log=None):
    files = []
    for root in roots:
        if not root or not os.path.isdir(root):
            if log:
                log(f"目录不存在：{root}")
            continue
        for dirpath, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for fn in names:
                if not fn.startswith(".") and os.path.splitext(fn)[1].lower() in EXTS:
                    files.append(os.path.join(dirpath, fn))
    excl = store.excluded_paths()   # 用户移出素材库的图，重扫也不加回来
    return [f for f in files if f not in excl]


def _new_files(files):
    """库里没有、或文件改过的图"""
    known = store.path_mtimes()
    out = []
    for f in files:
        try:
            if known.get(f) != os.stat(f).st_mtime:
                out.append(f)
        except OSError:
            pass
    return out


def _file_ctime(st):
    """文件创建时间：macOS 有 birthtime；Windows 的 ctime 就是创建时间；Linux 没有，退回修改时间"""
    bt = getattr(st, "st_birthtime", None)
    if bt:
        return bt
    return st.st_ctime if os.name == "nt" else st.st_mtime


def _backfill_ctime():
    """老库没有文件创建时间：启动时补上（只 stat，不重新解析）"""
    pairs = []
    for aid, p in store.missing_ctime():
        try:
            pairs.append((_file_ctime(os.stat(p)), aid))
        except OSError:
            pairs.append((0, aid))
    if pairs:
        store.set_ctime(pairs)


def scan_and_index(roots, only_new=False, log=print):
    """扫描目录 + 解析入库（线程内执行）。配置了识图模型时并发调用接口。
    only_new：只处理新图（定时监视用）。"""
    with REINDEX_LOCK:
        t0 = time.time()
        STATUS.update(ai_ok=0, ai_fail=0, ai_error="")
        files = _collect(roots, log)
        if only_new:
            files = _new_files(files)
            log(f"发现 {len(files)} 张新图，正在整理")
        else:
            log(f"扫描到 {len(files)} 张图片")
        use_vlm = config.library()["auto_ai"]
        cnt = {"new": 0, "skip": 0, "small": 0, "err": 0}
        done = [0]
        lock = threading.Lock()

        def work(fp):
            try:
                r = _index_one(fp, use_vlm)
            except Exception as e:
                r = "err"
                print(f"跳过 {fp}: {e}")
            with lock:
                cnt[r] += 1
                done[0] += 1
                if done[0] % 5 == 0 or done[0] == len(files):
                    log(f"已解析 {done[0]}/{len(files)}" + _ai_suffix())

        workers = VLM_WORKERS if (use_vlm and vlm_client.configured()) else 1
        with ThreadPoolExecutor(max_workers=workers) as ex:
            list(ex.map(work, files))
        _invalidate_vectors()
        log(("新图整理完成" if only_new else "索引完成") + f"：新增/更新 {cnt['new']}，未变化 {cnt['skip']}，小图跳过 {cnt['small']}，"
            f"出错 {cnt['err']}，用时 {time.time() - t0:.1f}s" + _ai_suffix())


def _ai_suffix():
    if STATUS["ai_fail"]:
        return f"（识图失败 {STATUS['ai_fail']} 张，已用 CLIP 兜底：{STATUS['ai_error'][:200]}）"
    return ""


def reclassify_all(only_missing=True, ids=None, log=print):
    """用识图模型重新整理已入库素材（不重算色板/向量）。ids：只整理选中的这些。
    手动改过的分类存在单独字段里，重新整理不会覆盖。"""
    with REINDEX_LOCK:
        STATUS.update(ai_ok=0, ai_fail=0, ai_error="")
        rows = store.by_ids(ids) if ids else store.all()
        todo = [a for a in rows if not only_missing or (_loads(a.get("ai")) or {}).get("engine") != "vlm"]
        log(f"识图整理：共 {len(todo)} 张")
        done = [0]
        lock = threading.Lock()

        def work(a):
            try:
                im = Image.open(a["path"])
                im.load()
                rgb = im.convert("RGB")
                ai, err = _ai_analyze(rgb, a["filename"])
                if ai:
                    ai["engine"] = "vlm"
                    STATUS["ai_ok"] += 1
                    cd = vlm_client.dims_of(ai)
                    metrics = {"color_language": _loads(a["color_language"]) or {},
                               "gradient": _loads(a["gradient"]) or {},
                               "composition": _loads(a["composition"]) or {}}
                    store.update_ai(a["id"], cd, _auto_tags(metrics, cd), ai)
                else:
                    STATUS["ai_fail"] += 1
                    STATUS["ai_error"] = err or "未配置识图模型"
            except Exception as e:
                STATUS["ai_fail"] += 1
                STATUS["ai_error"] = f"{type(e).__name__}: {e}"
            with lock:
                done[0] += 1
                if done[0] % 3 == 0 or done[0] == len(todo):
                    log(f"识图整理 {done[0]}/{len(todo)}" + _ai_suffix())

        with ThreadPoolExecutor(max_workers=VLM_WORKERS) as ex:
            list(ex.map(work, todo))
        log(f"识图整理完成：成功 {STATUS['ai_ok']}，失败 {STATUS['ai_fail']}" +
            (f"（{STATUS['ai_error'][:80]}）" if STATUS["ai_fail"] else ""))


def _auto_tags(metrics, clip_dim):
    tags = []
    cl = metrics.get("color_language", {}) or {}
    for k in ("saturation", "warm_cold", "contrast"):
        if cl.get(k):
            tags.append(cl[k])
    if (metrics.get("gradient") or {}).get("vertical_gradient"):
        tags.append("渐变背景")
    ar = (metrics.get("composition") or {}).get("aspect", 1)
    if ar <= 0.4:
        tags.append("长图")
    elif ar <= 0.85:
        tags.append("竖版")
    elif ar >= 1.3:
        tags.append("横版")
    else:
        tags.append("方图")
    return tags


def _run_async(fn, *args):
    if STATUS["scanning"]:
        return False
    STATUS["scanning"] = True

    def worker():
        try:
            fn(*args, log=lambda m: STATUS.update(progress=m))
            STATUS["last"] = STATUS["progress"]
        except Exception as e:
            STATUS["last"] = f"出错: {e}"
        finally:
            STATUS["scanning"] = False

    threading.Thread(target=worker, daemon=True).start()
    return True


def run_scan_async(roots):
    return _run_async(scan_and_index, roots)


WATCH_INTERVAL = 60     # 秒；定时看一眼素材目录里有没有新图


def _guess_roots():
    """老版本没记住添加过的目录：用库里图片所在的文件夹推出来（去掉子目录）"""
    folders = sorted({a["folder"] for a in store.all() if a.get("folder")})
    roots = []
    for f in folders:
        if not any(f == r or f.startswith(r.rstrip(os.sep) + os.sep) for r in roots):
            roots.append(f)
    return roots


def _watch_loop():
    while True:
        time.sleep(WATCH_INTERVAL)
        try:
            lib = config.library()
            roots = [r for r in lib["roots"] if os.path.isdir(r)]
            if not lib["watch"] or not roots or STATUS["scanning"]:
                continue
            if _new_files(_collect(roots)):
                _run_async(scan_and_index, roots, True)
        except Exception as e:
            print("监视目录出错:", e)


# ---- 素材库的派生分面：色调 / 版型 / 尺寸 / 整理状态 ----
TONES = [("红", "#e5484d"), ("橙", "#f08c2e"), ("黄", "#f2c94c"), ("绿", "#46a758"),
         ("青", "#2fb5b5"), ("蓝", "#3e7bfa"), ("紫", "#8e4ec6"), ("粉", "#ec6fa8"),
         ("棕", "#8b5e3c"), ("黑", "#1d1e22"), ("白", "#f4f2ee"), ("灰", "#8b8d93")]
RATIOS = ["正方形", "横版", "宽幅", "竖版", "长图"]
SIZES = ["小图 <1000px", "中图 1000–2000px", "大图 2000–4000px", "超大 ≥4000px"]
STATES = ["AI 已整理", "待 AI 整理", "手动改过分类"]


def _tone_of(c):
    h, l, s = c.get("h", 0) or 0, c.get("l", 0.5) or 0, c.get("s", 0) or 0
    if l < 0.16:
        return "黑"
    if l > 0.9 or (l > 0.8 and s < 0.3):
        return "白"
    if s < 0.12 or (s < 0.2 and 0.25 < l < 0.75 and not 15 <= h < 65):
        return "灰"
    if h < 15 or h >= 345:
        base = "红"
    elif h < 40:
        base = "橙"
    elif h < 65:
        base = "黄"
    elif h < 165:
        base = "绿"
    elif h < 200:
        base = "青"
    elif h < 255:
        base = "蓝"
    elif h < 290:
        base = "紫"
    else:
        base = "粉"
    if base in ("红", "橙", "黄") and (l < 0.4 or (s < 0.35 and l < 0.7)):
        return "棕"
    if base == "红" and l > 0.72:
        return "粉"
    return base


def _tones(palette):
    """主要色调：占画面 ≥20% 的色系（至少给出占比最大的一个）+ 最主要的彩色"""
    w = {}
    for c in palette or []:
        t = _tone_of(c)
        w[t] = w.get(t, 0) + (c.get("pct") or 0)
    if not w:
        return []
    ranked = sorted(w.items(), key=lambda x: -x[1])
    out = [t for i, (t, p) in enumerate(ranked) if i == 0 or p >= 20]
    # 白底/黑底的图很多：再补上占比最大的彩色（≥6%），否则蓝色海报会全被算成「白」
    for t, p in ranked:
        if t not in ("黑", "白", "灰"):
            if p >= 6 and t not in out:
                out.append(t)
            break
    return out


def _ratio_of(comp):
    ar = (comp or {}).get("aspect") or 1
    if ar >= 1.9:
        return "宽幅"
    if ar > 1.1:
        return "横版"
    if ar >= 0.9:
        return "正方形"
    if ar >= 0.5:
        return "竖版"
    return "长图"


def _size_of(comp):
    side = max((comp or {}).get("width") or 0, (comp or {}).get("height") or 0)
    return SIZES[0] if side < 1000 else SIZES[1] if side < 2000 else SIZES[2] if side < 4000 else SIZES[3]


TIME_BUCKETS = ["今天", "近 7 天", "近 30 天", "近 1 年", "更早"]


def _day_start():
    t = time.localtime()
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


def _time_buckets(ts, today0):
    """时间分面（累加口径：今天也算在近 7 天里）"""
    if not ts:
        return []
    if ts < today0 - 365 * 86400:
        return ["更早"]
    out = ["近 1 年"]
    if ts >= today0 - 29 * 86400:
        out.append("近 30 天")
    if ts >= today0 - 6 * 86400:
        out.append("近 7 天")
    if ts >= today0:
        out.append("今天")
    return out


def _parse_day(v, end=False):
    """YYYY-MM-DD → 当天 0 点（end=True 取次日 0 点）"""
    try:
        t = time.strptime(v, "%Y-%m-%d")
        return time.mktime(t) + (86400 if end else 0)
    except Exception:
        return None


def _under(path, root):
    root = root.rstrip(os.sep)
    return path == root or path.startswith(root + os.sep)


def _states_of(d):
    out = ["AI 已整理" if (d.get("ai") or {}).get("engine") == "vlm" else "待 AI 整理"]
    if d.get("manual"):
        out.append("手动改过分类")
    return out


# ---------------------------------------------------------------- HTTP

def _allowed_hosts():
    return {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _ndjson(self, events):
        """逐行推送 JSON 事件（每行一个），推完关连接。前端用 fetch 的流式读取边收边显示。"""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            for ev in events:
                self.wfile.write((json.dumps(ev, ensure_ascii=False) + "\n").encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass   # 用户关了面板或发起了新搜索：剩下的不用再推
        except Exception as e:
            try:
                self.wfile.write((json.dumps({"type": "error", "error": f"{type(e).__name__}: {e}"},
                                             ensure_ascii=False) + "\n").encode())
            except Exception:
                pass
        finally:
            events.close()

    def _file(self, path, ctype, cache=True):
        if not os.path.isfile(path):
            self._json({"error": "not found"}, 404)
            return
        with open(path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _guard(self, post=False):
        """只服务本机页面：
        - Host 必须是 127.0.0.1/localhost:端口（挡 DNS rebinding：恶意域名解析到 127.0.0.1 来读接口）
        - POST 若带 Origin 必须是本站；且必须是 application/json —— 跨站页面发 JSON
          会触发 CORS 预检，本服务不响应预检，请求就发不出来（原先任何网页都能让它扫描任意目录）
        """
        if self.headers.get("Host", "") not in _allowed_hosts():
            self._json({"error": "forbidden host"}, 403)
            return False
        if post:
            origin = self.headers.get("Origin")
            if origin and origin not in {"http://" + h for h in _allowed_hosts()}:
                self._json({"error": "forbidden origin"}, 403)
                return False
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                self._json({"error": "json only"}, 415)
                return False
        return True

    def _query(self):
        parsed = urllib.parse.urlparse(self.path)
        return parsed.path, dict(urllib.parse.parse_qsl(parsed.query))

    def do_GET(self):
        if not self._guard():
            return
        path, q = self._query()
        try:
            if path in ("/", "/index.html"):
                self._file(os.path.join(STATIC_DIR, "index.html"), "text/html; charset=utf-8", cache=False)
            elif path == "/app.js":
                self._file(os.path.join(STATIC_DIR, "app.js"), "application/javascript; charset=utf-8", cache=False)
            elif path == "/api/library":
                self._json(_library(q))
            elif path == "/api/asset":
                a = store.by_id(q.get("id"))
                self._json(_serialize(a) if a else {"error": "not found"}, 200 if a else 404)
            elif path == "/api/status":
                self._json(STATUS)
            elif path == "/api/creations":
                before = q.get("before")
                self._json({"items": store.creations(60, int(before) if (before or "").isdigit() else None),
                            "create_dir": CREATE_DIR, "image_ready": imagegen.configured(),
                            "model": config.image()["model"]})
            elif path == "/api/history":
                since = {"today": _day_start(), "7d": time.time() - 7 * 86400,
                         "30d": time.time() - 30 * 86400}.get(q.get("range", ""))
                before = q.get("before")
                items, total, n_img = store.creation_history(
                    q=(q.get("q") or "").strip(), mode=q.get("mode", ""), ratio=q.get("ratio", ""),
                    status=q.get("status", ""), since=since,
                    before=int(before) if (before or "").isdigit() else None)
                for it in items:
                    it["saved"] = bool(store.prompt_find(it.get("prompt") or ""))
                self._json({"items": items, "total": total, "images": n_img, "create_dir": CREATE_DIR})
            elif path == "/api/favs":
                self._json({"items": store.favs()})
            elif path == "/api/favs/urls":
                self._json({"urls": sorted(store.fav_urls())})
            elif path == "/api/prompts":
                items, tags = store.prompts(q=(q.get("q") or "").strip(), tag=q.get("tag", ""),
                                            sort=q.get("sort", "recent"))
                self._json({"items": items, "tags": tags})
            elif path == "/creation-file":
                fp = q.get("path", "")
                if _in_create_dir(fp) and os.path.isfile(fp):
                    ext = os.path.splitext(fp)[1].lower()
                    self._file(fp, "image/png" if ext == ".png" else "image/jpeg")
                else:
                    self._json({"error": "bad"}, 400)
            elif path == "/api/taxonomy":
                self._json({"taxonomy": vlm_client.TAXONOMY})
            elif path == "/api/sources":
                self._json({"sources": websearch.public_sources(), "default": websearch.DEFAULT_SOURCES})
            elif path == "/api/config":
                self._json(config.public() | {"clip_backend": clip.backend})
            elif path == "/thumb":
                # 只按文件名在缩略图目录里找（原先传任意绝对路径都能读，等于任意文件读取）。
                # 只取文件名还有个好处：库里存的是绝对路径，数据目录搬家后照样能显示。
                name = os.path.basename(q.get("path", "").replace("\\", "/"))
                tp = os.path.join(THUMB_DIR, name)
                if name and not name.startswith(".") and os.path.isfile(tp):
                    self._file(tp, "image/jpeg")
                else:
                    self._json({"error": "bad"}, 400)
            else:
                self._json({"error": "unknown"}, 404)
        except Exception as e:
            self._json({"error": str(e)}, 500)

    def do_POST(self):
        if not self._guard(post=True):
            return
        path, _ = self._query()
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            if path == "/api/scan":
                roots = [os.path.expanduser(r) for r in (body.get("roots") or STATUS["roots"])]
                if not roots:
                    self._json({"error": "no roots"}, 400)
                    return
                started = run_scan_async(roots)
                if started:
                    STATUS["roots"] = config.add_roots(roots)
                self._json({"ok": started, "error": "" if started else "正在处理中，请等当前任务完成"})
            elif path == "/api/reclassify":
                if not vlm_client.configured():
                    self._json({"ok": False, "error": "请先在「设置」里配置识图模型"})
                    return
                started = _run_async(reclassify_all, not body.get("all"))
                self._json({"ok": started, "error": "" if started else "正在处理中，请等当前任务完成"})
            elif path == "/api/assets/remove":
                n = store.remove(body.get("ids") or [])
                _invalidate_vectors()
                self._json({"ok": True, "removed": n})
            elif path == "/api/assets/classify":
                changes = {}
                for dim, label in (body.get("set") or {}).items():
                    if dim not in vlm_client.TAXONOMY:
                        continue
                    label = (label or "").strip()[:20]
                    changes[dim] = label or None
                if not changes:
                    self._json({"ok": False, "error": "没有要改的分类"})
                    return
                n = store.set_manual(body.get("ids") or [], changes)
                self._json({"ok": True, "updated": n})
            elif path == "/api/create":
                try:
                    self._json(_start_creation(body))
                except Exception as e:
                    self._json({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})
            elif path == "/api/creations/delete":
                c = store.creation(body.get("id"))
                if c and body.get("files"):
                    for f in c.get("files") or []:
                        if _in_create_dir(f.get("path", "")):
                            try:
                                os.remove(f["path"])
                            except OSError:
                                pass
                store.delete_creation(body.get("id"))
                self._json({"ok": True})
            elif path == "/api/creations/to-library":
                self._json(_creation_to_library(body.get("path") or ""))
            elif path == "/api/web/save":
                try:
                    self._json(_web_save(body))
                except Exception as e:
                    self._json({"ok": False, "error": str(e)[:200]})
            elif path == "/api/favs/remove":
                r = store.remove_fav(body.get("id"), body.get("url"))
                if r and body.get("file") and _in_create_dir(r.get("path") or ""):
                    try:
                        os.remove(r["path"])
                    except OSError:
                        pass
                self._json({"ok": True})
            elif path == "/api/prompts/save":
                text = (body.get("text") or "").strip()
                if not text:
                    self._json({"ok": False, "error": "提示词是空的"})
                    return
                pid = body.get("id")
                if not pid:
                    old = store.prompt_find(text)
                    if old:   # 同一段提示词只存一份
                        self._json({"ok": True, "item": old, "existed": True})
                        return
                item = store.save_prompt(text, (body.get("title") or "").strip()[:40] or _prompt_title(text),
                                         [str(t).strip()[:12] for t in body.get("tags") or []],
                                         body.get("source") or "", pid=pid, fav=body.get("fav"))
                self._json({"ok": True, "item": item})
            elif path == "/api/prompts/fav":
                store.prompt_set(int(body.get("id")), fav=1 if body.get("fav") else 0)
                self._json({"ok": True})
            elif path == "/api/prompts/use":
                store.prompt_used(int(body.get("id")))
                self._json({"ok": True})
            elif path == "/api/prompts/delete":
                store.delete_prompt(int(body.get("id")))
                self._json({"ok": True})
            elif path == "/api/prompt/optimize":
                try:
                    self._json(_optimize_prompt(body))
                except Exception as e:
                    self._json({"error": f"{type(e).__name__}: {str(e)[:200]}"})
            elif path == "/api/prompt-from-image":
                try:
                    self._json(_prompt_from_image(body))
                except Exception as e:
                    self._json({"error": f"{type(e).__name__}: {str(e)[:200]}"})
            elif path == "/api/roots/remove":
                # 不再监视这个目录（库里已有的图保留，可另外多选移出）
                self._json({"ok": True, "roots": config.remove_root(body.get("path") or "")})
            elif path == "/api/assets/prompt":
                try:
                    self._json(_gen_prompt(body.get("id"), bool(body.get("force"))))
                except Exception as e:
                    self._json({"error": f"{type(e).__name__}: {str(e)[:200]}"})
            elif path == "/api/assets/prompts":
                self._json({"items": _gen_prompts(body.get("ids") or [], bool(body.get("force")))})
            elif path == "/api/assets/analyze":
                ids = [i for i in (body.get("ids") or []) if str(i).isdigit()]
                if not vlm_client.configured():
                    self._json({"ok": False, "error": "请先在「设置」里配置识图模型"})
                    return
                if not ids:
                    self._json({"ok": False, "error": "没有选中素材"})
                    return
                started = _run_async(reclassify_all, False, ids)
                self._json({"ok": started, "error": "" if started else "正在处理中，请等当前任务完成"})
            elif path == "/api/excluded/restore":
                n = store.restore_excluded()
                _invalidate_vectors()
                self._json({"ok": True, "restored": n})
            elif path == "/api/similar":
                self._json(_similar(body))
            elif path == "/api/find-web":
                self._json(_find_web_refs(body))
            elif path == "/api/find-web/stream":
                self._ndjson(_find_web_stream(body))
            elif path == "/api/decompose":
                self._json(llm_client.decompose(body.get("brief") or ""))
            elif path == "/api/config":
                self._json(config.save(body) | {"clip_backend": clip.backend})
            elif path == "/api/config/test":
                try:
                    r = vlm_client.test_connection()
                    self._json({"ok": True, "sample": r})
                except Exception as e:
                    self._json({"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"})
            else:
                self._json({"error": "unknown"}, 404)
        except Exception as e:
            self._json({"error": str(e)}, 500)


# ---------------------------------------------------------------- 业务

def _loads(v):
    if v and isinstance(v, str):
        try:
            return json.loads(v)
        except Exception:
            return None
    return v


def _serialize(a):
    a = dict(a)
    for k in ("palette", "color_language", "gradient", "composition", "clip_dim", "tags", "ai", "manual",
              "gen_prompt"):
        a[k] = _loads(a.get(k))
    a.pop("clip_vec", None)
    man = a.get("manual") or {}
    if man:
        cd = dict(a.get("clip_dim") or {})
        for dim, label in man.items():
            rest = [x for x in (cd.get(dim) or []) if x and x[0] != label]
            cd[dim] = [[label, 100]] + rest[:2]
        a["clip_dim"] = cd
    a["manual"] = man
    comp = a.get("composition") or {}
    a["tones"] = _tones(a.get("palette"))
    a["ratio"] = _ratio_of(comp)
    a["size_cls"] = _size_of(comp)
    return a


DIMS = {"type": "类型", "lang": "设计语言", "scene": "场景"}
# 派生分面：查询参数 → (侧栏标题, 固定顺序, 取值函数 → 标签列表)
EXTRA = {
    "tone": ("色调", [t for t, _ in TONES], lambda d: d["tones"]),
    "ratio": ("版型", RATIOS, lambda d: [d["ratio"]]),
    "size": ("尺寸", SIZES, lambda d: [d["size_cls"]]),
    "status": ("整理状态", STATES, _states_of),
    "added": ("添加时间", TIME_BUCKETS, lambda d: d["_added_b"]),
    "ctime": ("创建时间", TIME_BUCKETS, lambda d: d["_ctime_b"]),
}
SORTS = {
    "added_desc": (lambda d: d.get("created") or 0, True),
    "added_asc": (lambda d: d.get("created") or 0, False),
    "ctime_desc": (lambda d: d.get("file_ctime") or 0, True),
    "ctime_asc": (lambda d: d.get("file_ctime") or 0, False),
    "name": (lambda d: (d.get("filename") or "").lower(), False),
}


def _library(q):
    """筛选 + 分面计数。三个维度可同时筛选；侧栏计数基于「只套用搜索词」的全集，
    不随维度筛选收缩（原先点一个分类后侧栏其他分类就消失了）。"""
    search = (q.get("search") or "").strip().lower()
    want = {dim: q.get(k) for k, dim in DIMS.items() if q.get(k)}
    want_x = {k: q.get(k) for k in EXTRA if q.get(k)}
    hide_low = q.get("hide_low") == "1"
    folder = (q.get("folder") or "").strip()
    # 自定义日期范围：added_from / added_to / ctime_from / ctime_to（YYYY-MM-DD，含首尾两天）
    ranges = []
    for k, col in (("added", "created"), ("ctime", "file_ctime")):
        lo, hi = _parse_day(q.get(k + "_from") or ""), _parse_day(q.get(k + "_to") or "", end=True)
        if lo or hi:
            ranges.append((col, lo, hi))
    today0 = _day_start()
    roots = config.library()["roots"]
    folder_cnt = {}
    facets = {dim: {} for dim in DIMS.values()}
    for k, (title, _, _) in EXTRA.items():
        facets[title] = {}
    out = []
    for a in store.all():
        d = _serialize(a)
        ai = d.get("ai") or {}
        if hide_low and ai.get("engine") == "vlm" and ai.get("设计参考价值", 100) < 40:
            continue
        if search:
            hay = " ".join([d.get("filename") or "", " ".join(d.get("tags") or []), _dim_str(d),
                            ai.get("描述", ""), " ".join(ai.get("关键词_cn", [])),
                            " ".join(ai.get("关键词_en", []))])
            if search not in hay.lower():
                continue
        d["_added_b"] = _time_buckets(d.get("created"), today0)
        d["_ctime_b"] = _time_buckets(d.get("file_ctime"), today0)
        fd = d.get("folder") or ""
        folder_cnt[fd] = folder_cnt.get(fd, 0) + 1
        if folder and not _under(fd, folder):
            continue
        if any((lo and (d.get(col) or 0) < lo) or (hi and (d.get(col) or 0) >= hi) for col, lo, hi in ranges):
            continue
        cd = d.get("clip_dim") or {}
        # 分面计数只按每维第一名计：原先按 Top3 计，一张图在侧栏里会被算三次
        for dim in DIMS.values():
            top = (cd.get(dim) or [[None]])[0][0]
            if top:
                facets[dim][top] = facets[dim].get(top, 0) + 1
        extra = {k: fn(d) for k, (_, _, fn) in EXTRA.items()}
        for k, (title, _, _) in EXTRA.items():
            for v in extra[k]:
                facets[title][v] = facets[title].get(v, 0) + 1
        if any(not _dim_match(cd.get(dim), label) for dim, label in want.items()):
            continue
        if any(v not in extra[k] for k, v in want_x.items()):
            continue
        out.append(d)
    key, rev = SORTS.get(q.get("sort") or "", SORTS["added_desc"])
    out.sort(key=key, reverse=rev)
    for d in out:
        d.pop("_added_b", None)
        d.pop("_ctime_b", None)
    try:
        offset = max(0, int(q.get("offset", "0")))
    except ValueError:
        offset = 0
    return {"total": len(out), "items": out[offset:offset + 500], "facets": facets,
            "extra": [{"key": k, "title": t, "order": o} for k, (t, o, _) in EXTRA.items()],
            "tone_colors": dict(TONES), "excluded": len(store.excluded_paths()),
            "ids": [d["id"] for d in out], "folders": _folder_tree(roots, folder_cnt)}


def _folder_tree(roots, cnt):
    """侧栏「文件夹」：添加过的目录 + 下一级子文件夹，带张数。
    计数和其他分面一样只套用搜索词，不随其他筛选变化。"""
    out, used = [], set()
    for r in roots:
        r = r.rstrip(os.sep)
        kids = {}
        total = 0
        for fd, n in cnt.items():
            if not _under(fd, r):
                continue
            used.add(fd)
            total += n
            rel = fd[len(r):].lstrip(os.sep)
            if rel:
                top = rel.split(os.sep)[0]
                kids[top] = kids.get(top, 0) + n
        out.append({"path": r, "name": os.path.basename(r) or r, "count": total,
                    "exists": os.path.isdir(r),
                    "children": [{"path": os.path.join(r, k), "name": k, "count": v}
                                 for k, v in sorted(kids.items(), key=lambda x: -x[1])]})
    # 不在任何已添加目录下的图（比如老库、目录已被移出监视）
    for fd, n in sorted(cnt.items()):
        if fd and fd not in used:
            out.append({"path": fd, "name": os.path.basename(fd) or fd, "count": n,
                        "exists": os.path.isdir(fd), "children": [], "loose": True})
    return out


def _dim_str(d):
    s = ""
    for k, v in (d.get("clip_dim") or {}).items():
        if v:
            s += k + " " + " ".join(x[0] for x in v) + " "
    return s


def _dim_match(scores, label):
    # 筛选按第一名匹配（与侧栏计数口径一致）
    return bool(scores) and scores[0][0] == label


RATIOS_STD = [(1, 1), (4, 5), (3, 4), (2, 3), (9, 16), (1, 2), (1, 3),
              (5, 4), (4, 3), (3, 2), (16, 9), (2, 1), (21, 9), (3, 1)]


def _std_ratio(w, h):
    """取最接近的常用画幅比例（生图工具大多只认这些）"""
    if not w or not h:
        return "1:1"
    import math
    r = math.log(w / h)
    a, b = min(RATIOS_STD, key=lambda x: abs(math.log(x[0] / x[1]) - r))
    return f"{a}:{b}"


def _prompt_fallback(d):
    """没配识图模型时：用已有的分析数据拼一版提示词（准确度有限）"""
    cd, cl, ai = d.get("clip_dim") or {}, d.get("color_language") or {}, d.get("ai") or {}
    top = lambda dim: [x[0] for x in (cd.get(dim) or [])[:2]]
    kind, style, scene = top("类型"), top("设计语言"), top("场景")
    colors = [c["hex"] for c in (d.get("palette") or [])[:4]]
    tones = "、".join(d.get("tones") or [])
    feel = "、".join(x for x in (cl.get("saturation"), cl.get("brightness"), cl.get("contrast"), cl.get("warm_cold")) if x)
    cn = "，".join(x for x in [
        ai.get("描述") or ("一张" + "/".join(kind) if kind else ""),
        ("风格：" + "、".join(style)) if style else "",
        ("用途：" + "、".join(scene)) if scene else "",
        (f"主色调 {tones}（{' '.join(colors)}）") if colors else "",
        feel, (d.get("gradient") or {}).get("vertical_gradient") and "渐变背景",
        "画面干净，高清，细节丰富"] if x)
    en = ", ".join(x for x in (ai.get("关键词_en") or [])[:8] + [
        (" ".join(style) + " style") if style else "", "color palette " + " ".join(colors) if colors else "",
        "clean composition, high detail, 4k"] if x)
    return {"主体": ai.get("描述") or "", "中文提示词": cn, "英文提示词": en,
            "负面提示词": "blurry, low quality, watermark, distorted text, extra fingers",
            "画面文字": "", "风格要点": style + scene, "engine": "local"}


def _gen_prompt(aid, force=False):
    a = store.by_id(aid)
    if not a:
        return {"error": "素材不存在"}
    d = _serialize(a)
    cached = d.get("gen_prompt")
    if cached and not force and cached.get("engine") == "vlm":
        out = cached
    elif vlm_client.configured():
        src = a["path"] if os.path.exists(a["path"]) else a.get("thumb")   # 原图被挪走时退回缩略图
        if not src or not os.path.exists(src):
            return {"error": "原图和缩略图都找不到了", "id": a["id"]}
        im = Image.open(src)
        im.load()
        out = vlm_client.gen_prompt(im.convert("RGB"), size=im.size)
        out["engine"] = "vlm"
        out["at"] = time.time()
        store.set_prompt(a["id"], out)
    else:
        out = _prompt_fallback(d)
    comp = d.get("composition") or {}
    out = dict(out, ratio=_std_ratio(comp.get("width"), comp.get("height")), id=a["id"],
               filename=a["filename"], thumb=a.get("thumb"))
    return out


def _gen_prompts(ids, force=False):
    ids = [int(i) for i in ids if str(i).isdigit()][:60]

    def one(i):
        try:
            return _gen_prompt(i, force)
        except Exception as e:
            return {"id": i, "error": f"{type(e).__name__}: {str(e)[:160]}"}
    with ThreadPoolExecutor(max_workers=VLM_WORKERS) as ex:
        return list(ex.map(one, ids))


# ---------------------------------------------------------------- 创作工作台
CREATE_POOL = ThreadPoolExecutor(max_workers=4)   # 同时最多 4 张在生成
LIB_SUBDIR = "AI 创作"                            # 「加入素材库」的作品复制到这里，并作为素材目录


def _in_create_dir(p):
    try:
        return os.path.realpath(p).startswith(os.path.realpath(CREATE_DIR) + os.sep)
    except Exception:
        return False


def _load_ref(ref, idx, stamp):
    """一张参考图 → (PIL 图, 记录)。来源：素材库 id / 上传的 base64 / 之前生成的作品"""
    if ref.get("id") is not None:
        a = store.by_id(ref["id"])
        if not a:
            raise ValueError("参考图素材不存在")
        src = a["path"] if os.path.exists(a["path"]) else a.get("thumb")
        im = Image.open(src)
        im.load()
        return im.convert("RGB"), {"kind": "asset", "id": a["id"], "thumb": a.get("thumb"),
                                   "name": a["filename"]}
    if ref.get("file"):
        if not _in_create_dir(ref["file"]) or not os.path.isfile(ref["file"]):
            raise ValueError("参考图文件不存在")
        im = Image.open(ref["file"])
        im.load()
        return im.convert("RGB"), {"kind": "file", "path": ref["file"], "name": os.path.basename(ref["file"])}
    if ref.get("b64"):
        im = _decode_upload(ref["b64"])
        d = os.path.join(CREATE_DIR, "refs")
        os.makedirs(d, exist_ok=True)
        fp = os.path.join(d, f"{stamp}_{idx}.jpg")
        t = im.copy()
        t.thumbnail((2048, 2048))
        t.save(fp, "JPEG", quality=90)
        return im, {"kind": "file", "path": fp, "name": ref.get("name") or os.path.basename(fp)}
    raise ValueError("参考图格式不对")


def _start_creation(body):
    if not imagegen.configured():
        return {"ok": False, "error": "请先在「设置 · 生图模型」里配置（用火山方舟的话会自动复用识图的密钥）"}
    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        return {"ok": False, "error": "请先写提示词（可以点「根据参考图写提示词」自动生成）"}
    refs_in = (body.get("refs") or [])[:10]
    mode = body.get("mode") if body.get("mode") in imagegen.MODES else "style"
    n = max(1, min(4, int(body.get("n") or 1)))
    quality = body.get("quality") if body.get("quality") in imagegen.QUALITY else "2K"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    imgs, recs = [], []
    for i, r in enumerate(refs_in):
        im, rec = _load_ref(r, i, stamp)
        imgs.append(im)
        recs.append(rec)
    ratio = body.get("ratio") or "auto"
    if ratio == "auto":
        ratio = _std_ratio(*imgs[0].size) if imgs else "1:1"
    size = imagegen.size_for(ratio, quality)
    full = imagegen.build_prompt(prompt, mode, len(imgs))
    params = {"mode": mode, "ratio": ratio, "quality": quality, "n": n, "size": size,
              "model": config.image()["model"]}
    cid = store.add_creation(prompt, params, recs)
    threading.Thread(target=_run_creation, args=(cid, full, imgs, size, n), daemon=True).start()
    return {"ok": True, "id": cid}


def _run_creation(cid, prompt, imgs, size, n):
    out_dir = os.path.join(CREATE_DIR, time.strftime("%Y-%m-%d"))
    os.makedirs(out_dir, exist_ok=True)
    files, errors = [], []
    lock = threading.Lock()

    def one(i):
        try:
            raw = imagegen.generate_one(prompt, imgs, size)
            im = Image.open(BytesIO(raw))
            ext = "png" if (im.format or "").upper() == "PNG" else "jpg"
            fp = os.path.join(out_dir, f"作品{cid}_{i + 1}_{time.strftime('%H%M%S')}.{ext}")
            with open(fp, "wb") as f:
                f.write(raw)
            with lock:
                files.append({"path": fp, "w": im.size[0], "h": im.size[1]})
                store.update_creation(cid, files=sorted(files, key=lambda x: x["path"]))
        except Exception as e:
            with lock:
                errors.append(f"{type(e).__name__}: {str(e)[:200]}")

    list(CREATE_POOL.map(one, range(n)))
    status = "done" if not errors else ("partial" if files else "failed")
    store.update_creation(cid, status=status, error="；".join(dict.fromkeys(errors))[:600] or None,
                          done=time.time())


def _creation_to_library(path):
    """把一张作品加入素材库：复制到「AI 创作」目录（作为素材目录记住），再入库解析"""
    if not _in_create_dir(path) or not os.path.isfile(path):
        return {"ok": False, "error": "作品文件不存在"}
    lib = os.path.join(CREATE_DIR, LIB_SUBDIR)
    os.makedirs(lib, exist_ok=True)
    dst = os.path.join(lib, os.path.basename(path))
    if not os.path.exists(dst):
        import shutil
        shutil.copy2(path, dst)
    STATUS["roots"] = config.add_roots([lib])

    def work():
        try:
            _index_one(dst, config.library()["auto_ai"])
            STATUS["last"] = "作品已加入素材库：" + os.path.basename(dst)
        except Exception as e:
            STATUS["last"] = f"作品入库失败：{e}"
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True, "path": dst}


WEB_SUBDIR = {"library": "网络参考", "ref": "refs", "fav": "收藏"}


def _download_web_image(r):
    """把一张搜索结果下载到本地：先取原图（普通请求，不伪造来源），拿不到再用 Bing 缩略图。
    返回 (PIL 图, 原始字节, 扩展名)"""
    import urllib.request
    last = None
    for u in (r.get("url"), r.get("thumb")):
        if not u or not str(u).startswith(("http://", "https://")):
            continue
        try:
            req = urllib.request.Request(u, headers={"User-Agent": websearch.UA,
                                                     "Accept": "image/avif,image/webp,image/*,*/*;q=0.8"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = resp.read(30 * 1024 * 1024 + 1)
            if len(data) > 30 * 1024 * 1024:
                raise ValueError("图片超过 30MB")
            im = Image.open(BytesIO(data))
            im.load()
            if min(im.size) < 64:
                raise ValueError("图太小")
            fmt = (im.format or "JPEG").upper()
            return im, data, {"PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}.get(fmt, ".jpg")
        except Exception as e:
            last = e
    raise RuntimeError(f"下载失败：{last}")


def _web_save(body):
    """搜索结果 → 本地文件。purpose：library 加入素材库 / ref 作为创作参考图 / fav 收藏"""
    purpose = body.get("purpose") or "ref"
    if purpose not in WEB_SUBDIR:
        return {"ok": False, "error": "bad purpose"}
    im, data, ext = _download_web_image(body)
    d = os.path.join(CREATE_DIR, WEB_SUBDIR[purpose])
    os.makedirs(d, exist_ok=True)
    title = re.sub(r'[\\/:*?"<>|\s]+', "_", (body.get("title") or "").strip())[:30].strip("_") or "参考图"
    h = hashlib.md5((body.get("url") or body.get("thumb") or "").encode()).hexdigest()[:8]
    if im.format == "GIF" or purpose == "ref":
        ext = ".jpg"   # 参考图统一转 JPEG，生图接口吃得下
        fp = os.path.join(d, f"{title}_{h}{ext}")
        im.convert("RGB").save(fp, "JPEG", quality=92)
    else:
        fp = os.path.join(d, f"{title}_{h}{ext}")
        with open(fp, "wb") as f:
            f.write(data)
    out = {"ok": True, "path": fp, "w": im.width, "h": im.height, "name": os.path.basename(fp)}
    if purpose == "library":
        STATUS["roots"] = config.add_roots([d])

        def work():
            try:
                _index_one(fp, config.library()["auto_ai"])
                STATUS["last"] = "参考图已加入素材库：" + os.path.basename(fp)
            except Exception as e:
                STATUS["last"] = f"参考图入库失败：{e}"
        threading.Thread(target=work, daemon=True).start()
    elif purpose == "fav":
        out["item"] = store.add_fav(body.get("url") or body.get("thumb"), body.get("page") or "",
                                    body.get("title") or "", body.get("source") or "", body.get("thumb") or "",
                                    fp, im.width, im.height)
    return out


def _prompt_title(text):
    """提示词库条目的默认标题：取第一句的前 16 个字"""
    t = re.split(r"[，,。.；;\n]", text.strip())[0].strip()
    return (t[:16] + "…") if len(t) > 16 else t


def _optimize_prompt(body):
    """一键优化提示词：豆包看原提示词（和最多 3 张参考图）改写成更完整的生图提示词"""
    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        return {"error": "先写一句想画什么，再来优化"}
    if not vlm_client.configured():
        return {"error": "需要先在设置里配置识图模型（豆包），优化提示词要用它"}
    imgs = []
    for i, ref in enumerate((body.get("refs") or [])[:3]):
        try:
            if ref.get("b64"):
                imgs.append(_decode_upload(ref["b64"]))
            else:
                imgs.append(_load_ref(ref, i, "opt")[0])
        except Exception:
            pass
    t0 = time.time()
    out = vlm_client.optimize_prompt(prompt, body.get("mode") or "free", imgs)
    out["ms"] = int((time.time() - t0) * 1000)
    return out


def _prompt_from_image(body):
    if body.get("id") is not None:
        return _gen_prompt(body["id"], bool(body.get("force")))
    if body.get("file") and _in_create_dir(body["file"]):
        im = Image.open(body["file"])
        im.load()
    elif body.get("b64"):
        im = _decode_upload(body["b64"])
    else:
        return {"error": "没有图片"}
    if not vlm_client.configured():
        return {"error": "需要先配置识图模型才能从图片写提示词"}
    out = vlm_client.gen_prompt(im.convert("RGB"), size=im.size)
    out["engine"] = "vlm"
    out["ratio"] = _std_ratio(*im.size)
    return out


def _decode_upload(b64):
    raw = base64.b64decode(b64.split(",")[-1])
    if len(raw) > 40 * 1024 * 1024:
        raise ValueError("图片超过 40MB")
    im = Image.open(BytesIO(raw))
    im.load()
    return im.convert("RGB")


def _has_cn(s):
    return any("一" <= ch <= "鿿" for ch in s)


def _find_web_stream(body):
    """按图找全网参考图（逐步返回）。输入 id（库内素材）或 image_b64（上传）。

    依次产出事件：
      {"type": "meta", ...检索词、识图结果、色板…}
      {"type": "batch", "route": 路线名, "results": [...]}   每一路搜完、打完分就发一批（已按分数排好）
      {"type": "done", "errors": [...], "rerank": {...}, "total": n}
      出错时 {"type": "error", "error": "..."}
    原来要等 6~7 路全部搜完、全部打分（15 秒以上）才一次性返回；现在第一路通常 3~5 秒就能先显示。
    检索词优先级：补充说明拆解 > 识图模型关键词 > 分类标签（见 websearch.plan_queries / plan_inspiration）
    """
    src_name, clip_dim, ai, palette, src_vec = "", None, None, [], None
    a = store.by_id(body.get("id")) if body.get("id") is not None else None
    if a:
        d = _serialize(a)
        src_name, clip_dim, ai, palette = d["filename"], d.get("clip_dim"), d.get("ai"), d.get("palette") or []
        if a.get("clip_vec"):
            src_vec = np.frombuffer(a["clip_vec"], dtype="<f4")
    elif body.get("image_b64"):
        try:
            img = _decode_upload(body["image_b64"])
        except Exception as e:
            yield {"type": "error", "error": f"图片解析失败：{e}"}
            return
        src_name = body.get("name") or "上传图片"
        palette = analyze_image(img).get("colors") or []
        vec = clip.embed(img) if clip.available else None
        src_vec = np.asarray(vec, dtype="f4") if vec else None
        clip_dim, ai = _classify(img, src_name, vec)
    else:
        yield {"type": "error", "error": "no image"}
        return

    keywords = (body.get("keywords") or "").strip()
    brief = (body.get("brief") or "").strip()
    count = max(4, min(60, int(body.get("count") or 24)))
    cn = bool(body.get("cn", True))

    mode = "content" if body.get("mode") == "content" else "style"
    # 旧素材的识图结果里没有「灵感词」：找灵感时现场补一次识图并存库（约 3 秒、0.2 分钱，只补一次）
    if mode == "style" and a and vlm_client.configured() and not (ai or {}).get("灵感词_en"):
        try:
            from PIL import Image
            im = Image.open(a["path"])
            im.load()
            new_ai = vlm_client.analyze(im.convert("RGB"), src_name, (a.get("width"), a.get("height")))
            new_ai["engine"] = "vlm"
            clip_dim = vlm_client.dims_of(new_ai) or clip_dim
            store.update_ai(a["id"], clip_dim, d.get("tags") or [], new_ai)
            ai = new_ai
        except Exception as e:
            print(f"[find-web] 补灵感词失败：{e}")

    dec = llm_client.decompose(brief) if brief else None
    vlm_ai = ai if (ai or {}).get("engine") == "vlm" else None
    query_en, query_cn, seed, how = websearch.plan_queries(clip_dim, vlm_ai, dec)
    if mode == "style":
        insp_en, insp_cn, how = websearch.plan_inspiration(clip_dim, vlm_ai, dec, palette)
        query_en, query_cn = " / ".join(insp_en), " / ".join(insp_cn)

    # 追加关键词：中文词在中文路做必选；英文路翻译后必选，翻不了的并进查询词
    # （原先把中文词也当英文路的必选条件，英文标题里不可能有中文 → 英文路直接归零）
    must_cn, must_en, extra_en = [], [], []
    for w in websearch.split_words(keywords):
        if _has_cn(w):
            must_cn.append(w)
            e = llm_client.to_en(w)
            if e:
                must_en.append(e)
            else:
                extra_en.append(w)
        else:
            must_en.append(w)
            query_cn = (query_cn + " " + w).strip()
    if extra_en:
        query_en = (query_en + " " + " ".join(extra_en)).strip()

    exclude_en, exclude_cn = [], []
    for w in (dec or {}).get("排除") or []:
        exclude_cn.append(w)
        e = llm_client.to_en(w)
        if e:
            exclude_en.append(e)

    rerank = src_vec is not None and clip.available and body.get("rerank", True)
    pool = min(75, int(count * 2.5)) if rerank else count
    if mode == "style" and extra_en:
        insp_en = [f"{q} {' '.join(extra_en)}" for q in insp_en]
    kw = dict(must=must_en or None, must_cn=must_cn or None,
              exclude=exclude_en or None, exclude_cn=exclude_cn or None, cn=cn, probe=False)
    if mode == "style":
        srcs = [x for x in (body.get("sources") or []) if isinstance(x, str)][:30] or None
        jobs = websearch.inspiration_jobs(insp_en, insp_cn, count=pool, sources=srcs,
                                          strict=body.get("strict", True) is not False, **kw)
        if not jobs:
            yield {"type": "error", "error": "没有选中可用的来源站点（关闭「含国内站点」时只能用国际站）"}
            return
    else:
        jobs = websearch.multi_jobs(query_en, query_cn, count=pool,
                                    lang_cn=seed if len(seed) <= 8 else "", **kw)

    yield {"type": "meta", "query": query_en, "query_cn": query_cn, "how": how, "keywords": keywords,
           "source": src_name, "clip_dim": clip_dim, "ai": ai, "palette": palette[:6],
           "decompose": dec, "mode": mode, "routes": [n for n, _ in jobs], "rerank_on": bool(rerank)}

    t0 = time.time()
    q = src_vec / (np.linalg.norm(src_vec) or 1.0) if rerank else None
    seen, pages, kept_vecs = set(), {}, []
    errs, total, cand, scored_n, fetched_n, dups = [], 0, 0, 0, 0, 0
    per_page = 2 if mode == "style" else 99

    def work(name, job):
        """在各自线程里：搜索 → 打分 → 探尺寸。各路互不等待，谁先好谁先显示。"""
        if job is None:
            out, e = [], []
        elif isinstance(job, list):
            out, e = job, []
        else:
            out, e = websearch.run_job(job)
        # 本路内先按作品页去重（Behance 一个项目十几张同组图），少下载、少打分
        loc_pages, pre = {}, []
        for r in out:
            pg = r.get("page") or r["url"]
            if loc_pages.get(pg, 0) >= per_page:
                continue
            loc_pages[pg] = loc_pages.get(pg, 0) + 1
            r["via"] = r.get("via") or name
            pre.append(r)
        scored, unscored, fetched = ([], pre, 0)
        if rerank and pre:
            scored, unscored, fetched = _score_batch(pre, q, mode)
            if mode == "style":
                # 和原图相似度太低的基本是跑题（logo、刀版图、发型照…），宁缺毋滥，不够的由站外补充补
                scored = [t for t in scored if (t[2].get("vsim") or 0) >= STYLE_MIN_VSIM]
        websearch.probe_sizes([r for _, _, r in scored] + unscored, workers=16)
        return name, scored, unscored, fetched, e

    def emit(scored, unscored):
        """跨路去重（同 URL / 同作品页 / 向量几乎一样），返回这一批要显示的结果"""
        nonlocal total, cand, scored_n, fetched_n, dups
        batch = []
        for item in [(v, r) for _, v, r in scored] + [(None, r) for r in unscored]:
            v, r = item
            pg = r.get("page") or r["url"]
            if r["url"] in seen or pages.get(pg, 0) >= per_page:
                continue
            if v is not None and any(float(v @ kv) > 0.97 for kv in kept_vecs):
                dups += 1
                continue
            seen.add(r["url"])
            pages[pg] = pages.get(pg, 0) + 1
            if v is not None:
                kept_vecs.append(v)
            batch.append(r)
        cand += len(scored) + len(unscored)
        scored_n += len(scored)
        total += len(batch)
        return batch

    # 选的站多时最多 12 路并发（再多容易被 Bing 限流）
    with ThreadPoolExecutor(max_workers=min(12, len(jobs) or 1)) as ex:
        futs = [ex.submit(work, n, j) for n, j in jobs]
        for f in as_completed(futs):
            try:
                name, scored, unscored, fetched, e = f.result()
            except Exception as ex_:
                continue
            fetched_n += fetched
            if e and not scored and not unscored:
                errs.append(f"{name}: {e[0]}")
            # 空批次也发：前端靠它知道这一路已搜完（进度条）
            yield {"type": "batch", "route": name, "results": emit(scored, unscored)}

    # 找灵感：所选站点凑不够数时，全网搜「主体 + 风格」补齐（已标注「站外补充」）
    if total < count and mode == "style":
        extra = websearch.open_jobs(insp_en, insp_cn, count=max(30, (count - total) * 2),
                                    subject=websearch.subject_of(clip_dim, vlm_ai) if not dec else ("", ""),
                                    **{k: kw[k] for k in ("must", "must_cn", "exclude", "exclude_cn", "cn")})
        with ThreadPoolExecutor(max_workers=len(extra) or 1) as ex:
            futs = [ex.submit(work, n, j) for n, j in extra]
            for f in as_completed(futs):
                try:
                    name, scored, unscored, fetched, e = f.result()
                except Exception:
                    continue
                fetched_n += fetched
                for r in [x for _, _, x in scored] + unscored:
                    r["from_open"] = True
                # 补充结果只要比较像的（打不了分的不要），且只补到够数为止
                scored = [t for t in scored if (t[2].get("vsim") or 0) >= OPEN_MIN_VSIM
                          and (t[2].get("refq") is None or t[2]["refq"] >= OPEN_MIN_REFQ)]
                batch = emit(scored, [])
                yield {"type": "batch", "route": name, "results": batch}
                if total >= count:
                    break

    # 找同类：结果不够时用色板补一批（已标注）
    if total < count and not keywords and mode == "content":
        pq = websearch.build_palette_query(palette, clip_dim)
        if pq:
            out = websearch.search_images(pq, count=count, exclude=exclude_en or None, probe=False)
            for r in out:
                r["from_palette"] = True
            _, scored, unscored, fetched, _ = work("色板补充", out)
            fetched_n += fetched
            batch = emit(scored, unscored)
            if batch:
                yield {"type": "batch", "route": "色板补充", "results": batch}

    if not total and errs:
        yield {"type": "error", "error": "搜索失败：" + "；".join(errs[:2])}
        return
    yield {"type": "done", "errors": errs, "total": total,
           "rerank": {"enabled": bool(rerank), "pool": cand, "scored": scored_n, "dups": dups,
                      "fetched": fetched_n, "ms": int((time.time() - t0) * 1000)}}


def _find_web_refs(body):
    """一次性版本（旧接口 / 脚本用）：收完全部批次，按分数取前 count 条"""
    count = max(4, min(60, int(body.get("count") or 24)))
    res, results = {}, []
    for ev in _find_web_stream(body):
        t = ev.pop("type")
        if t == "error":
            return {"error": ev["error"], "query": res.get("query", ""),
                    "query_cn": res.get("query_cn", ""), "results": []}
        if t == "batch":
            results.extend(ev["results"])
        else:
            res.update(ev)
    if res.get("rerank_on"):
        results.sort(key=lambda r: -(r.get("score") if r.get("score") is not None else -9))
    results = results[:count]
    res["results"] = results
    res["supplemented"] = sum(1 for r in results if r.get("from_palette"))
    return res


# 结果缩略图的向量缓存（URL → 向量）：「重新搜索」「追加关键词」时大量候选会重复，不必再下载再算
_THUMB_VEC = {}
_THUMB_VEC_LOCK = threading.Lock()
_THUMB_VEC_MAX = 4000


def _small_thumb(u):
    if "mm.bing.net/th" in (u or ""):
        return u + ("&" if "?" in u else "?") + "w=224&h=224&c=7"
    return u


STYLE_MIN_VSIM = 50     # 找灵感：与原图视觉相似度低于 50% 的不显示（实测低于这个基本跑题）
OPEN_MIN_REFQ = 60      # 站外补充还要「像品牌作品」（0~100）：挡掉购物页白底图、随手拍
OPEN_MIN_VSIM = 55      # 站外补充只收与原图视觉相似度 ≥ 55% 的（CLIP，同主体同风格一般 60~80）
QUALITY_WEIGHT = 0.4    # 找灵感模式下「像品牌作品」分的权重（见 _ref_quality）


def _ref_quality(vecs):
    """候选图「像不像值得参考的品牌作品」，0~1。

    用 CLIP 零样本：品牌大片/商业摄影/获奖海报/VI 提案 vs 风景照/配色卡/模板/
    图库照/网页截图/长图文/缩略图拼图（描述见 vocab.REF_QUALITY）。
    文本向量缺失（旧模型文件）时返回 None，不影响排序。"""
    try:
        from vocab import REF_QUALITY
        pos = clip._text_vecs("_ref_pos", REF_QUALITY["pos"])
        neg = clip._text_vecs("_ref_neg", REF_QUALITY["neg"])
    except Exception:
        return None
    logits = 100.0 * np.concatenate([vecs @ pos.T, vecs @ neg.T], axis=1)
    logits -= logits.max(axis=1, keepdims=True)
    p = np.exp(logits)
    p /= p.sum(axis=1, keepdims=True)
    return p[:, :pos.shape[0]].sum(axis=1)


MIN_REFQ = 0.15   # 找灵感模式下「品牌作品分」低于此值（几乎确定是截图/配色卡/长图文）直接不显示


def _score_batch(results, q, mode="content"):
    """给一批候选打分：下载 224px 小图 → CLIP 向量 → 与原图余弦相似度（找灵感时再叠加品牌作品分）。

    返回 (scored, unscored, fetched)：scored 为 [(score, vec, r)] 已按分数降序，
    r 上带 vsim（与原图相似度 %）和 refq（品牌作品分，找灵感时）。拿不到缩略图的放 unscored。
    """
    todo = []
    with _THUMB_VEC_LOCK:
        for r in results:
            key = r.get("thumb") or r.get("url")
            r["_key"] = key
            if key not in _THUMB_VEC:
                todo.append(r)
    fetched = 0
    if todo:
        # 只为打分下载 224px 小图（Bing 缩略图支持 w/h 参数），32 并发：
        # 实测 72 张从 10.1s 降到 4.5s；页面显示仍用原缩略图
        with ThreadPoolExecutor(max_workers=32) as ex:
            ims = list(ex.map(lambda r: websearch.fetch_thumb(_small_thumb(r["_key"]), timeout=4), todo))
        ok = [(r, im) for r, im in zip(todo, ims) if im is not None]
        fetched = len(ok)
        vecs = clip.embed_many([im for _, im in ok]) if ok else None
        with _THUMB_VEC_LOCK:
            if len(_THUMB_VEC) > _THUMB_VEC_MAX:
                _THUMB_VEC.clear()
            if vecs is not None:
                for (r, _), v in zip(ok, vecs):
                    _THUMB_VEC[r["_key"]] = v
    scored, unscored = [], []
    for r in results:
        v = _THUMB_VEC.get(r.pop("_key"))
        if v is None:
            unscored.append(r)
            continue
        sim = float(v @ q)
        r["vsim"] = round(sim * 100, 1)
        scored.append((sim, v, r))
    # 找灵感：只按「和原图像不像」排，色调相近的风景照、配色卡会排到前面；
    # 再叠加「像不像品牌作品」分，把它们往后压
    if mode == "style" and scored:
        rq = _ref_quality(np.stack([v for _, v, _ in scored]))
        if rq is not None:
            nxt = []
            for k, (sim, v, r) in enumerate(scored):
                r["refq"] = round(float(rq[k]) * 100)
                if rq[k] < MIN_REFQ:
                    continue
                nxt.append((sim + QUALITY_WEIGHT * (float(rq[k]) - 0.5), v, r))
            scored = nxt
    scored.sort(key=lambda t: -t[0])
    for sc, _, r in scored:
        r["score"] = round(sc, 4)
    return scored, unscored, fetched


def _rerank(results, src_vec, keep, mode="content"):
    """视觉重排序（一次性版本）：全部候选打分后取前 keep 条，近似重复只留一张。"""
    t0 = time.time()
    q = src_vec / (np.linalg.norm(src_vec) or 1.0)
    scored, unscored, fetched = _score_batch(results, q, mode)
    kept, kept_vecs, dups = [], [], 0
    for _, v, r in scored:
        if any(float(v @ kv) > 0.97 for kv in kept_vecs):
            dups += 1
            continue
        kept.append(r)
        kept_vecs.append(v)
    out = (kept + unscored)[:keep]
    return out, {"enabled": True, "pool": len(results), "scored": len(scored), "dups": dups,
                 "fetched": fetched, "ms": int((time.time() - t0) * 1000)}


_VEC_CACHE = {"ids": None, "mat": None}
_VEC_LOCK = threading.Lock()


def _invalidate_vectors():
    _VEC_CACHE["ids"] = None


def _vectors():
    with _VEC_LOCK:
        if _VEC_CACHE["ids"] is None:
            rows = store.vectors()
            ids = [r[0] for r in rows]
            mat = (np.stack([np.frombuffer(r[1], dtype="<f4") for r in rows])
                   if rows else np.zeros((0, 512), "f4"))
            norms = np.linalg.norm(mat, axis=1, keepdims=True)
            _VEC_CACHE.update(ids=ids, mat=mat / np.where(norms == 0, 1, norms))
        return _VEC_CACHE["ids"], _VEC_CACHE["mat"]


def _similar(body):
    """库内相似：CLIP 向量余弦（numpy 矩阵一次算完）。上传图现场算向量。"""
    aid = body.get("id")
    q = None
    if aid is not None:
        a = store.by_id(aid)
        if a and a["clip_vec"]:
            q = np.frombuffer(a["clip_vec"], dtype="<f4")
    elif body.get("image_b64") and clip.available:
        q = np.asarray(clip.embed(_decode_upload(body["image_b64"])), dtype="f4")
    if q is None:
        return {"error": "这张图没有向量（CLIP 未启用）", "results": []}
    ids, mat = _vectors()
    if not ids:
        return {"results": []}
    sims = mat @ (q / (np.linalg.norm(q) or 1))
    out = []
    for i in np.argsort(-sims):
        if str(ids[i]) == str(aid):
            continue
        a = store.by_id(ids[i])
        if a:
            out.append(_serialize(a) | {"sim": round(float(sims[i]) * 100, 1)})
        if len(out) >= 24:
            break
    return {"results": out}


def serve(port=8111, roots=None, host="127.0.0.1"):
    """创建 HTTP 服务（不阻塞，调用方 serve_forever）。port=0 自动选空闲端口（桌面版用）。"""
    global PORT
    server = ThreadingHTTPServer((host, port), Handler)
    PORT = server.server_address[1]
    if not config.library()["roots"] and store.count():
        config.add_roots(_guess_roots())
    STATUS["roots"] = config.library()["roots"]
    threading.Thread(target=_backfill_ctime, daemon=True).start()
    if roots:
        STATUS["roots"] = config.add_roots(roots)
        run_scan_async(roots)
    threading.Thread(target=_watch_loop, daemon=True).start()
    return server


def main():
    args = sys.argv[1:]
    port = 8111
    if "--port" in args:
        i = args.index("--port")
        port = int(args[i + 1])
        del args[i:i + 2]
    roots = [os.path.expanduser(r) for r in args]
    server = serve(port, roots)
    print(f"Design Fanxi 已启动: http://127.0.0.1:{PORT}")
    print(f"数据目录: {DATA_DIR}")
    print(f"识图模型: {'已配置' if vlm_client.configured() else '未配置（界面右上角「设置」里填写）'}")
    print(f"素材目录: {roots or '(未指定，界面里添加)'}")
    server.serve_forever()


if __name__ == "__main__":
    main()
