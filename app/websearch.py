# -*- coding: utf-8 -*-
"""Bing 图片搜索：关键词找全网参考图。

解析策略：Bing 的 <a class="iusc"> 元素把元数据放在 m="..." 属性里，是一段 JSON。
不同版本/地区的 Bing 字段名不一致，这里做多字段兼容：
  - 原图: murl   缩略: turl   来源页: purl
  - 尺寸:  新版 w/h 或 tw/th，旧版 t1/tw/th
  - 标题:  新版 t 或 desc，旧版 t1
"""

import json
import re
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# 完整浏览器指纹头：缺了会被 Bing 判定为低流量，降级返回精简页（只有 1~2 条结果）
_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Sec-Ch-Ua": '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"macOS"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}


def _fetch(url, timeout=15, retries=2):
    """抓取页面，失败自动重试。

    Bing 偶发返回连接重置/超时。若不重试，一次抖动就会让整次搜索静默归零，
    上层再拿补充查询填满，用户看到的是「搜到了」但内容完全不对。
    """
    import time
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", errors="ignore")
        except Exception as e:
            last = e
            if attempt < retries:
                time.sleep(0.8 * (attempt + 1))
    raise last


def _bing_urls(q, market, offset, count):
    """一页 Bing 图搜的候选地址（按顺序试，第一个有结果的用）。
    实测（2026-12）：www.bing.com 带 mkt=zh-CN 或中文词会直接回「未找到结果」空页，
    国内站的路线因此全部归零；同样的中文查询走 cn.bing.com 能回 60~70 张。
    英文仍走 www（cn 上英文召回少一半）。"""
    zh = market.startswith("zh") or bool(re.search(r"[\u4e00-\u9fff]", urllib.parse.unquote(q)))
    www = (f"https://www.bing.com/images/search?q={q}&mkt=en-US&setlang=en"
           f"&form=HDRSC2&first={offset}&count={min(count, 105)}")
    if not zh:
        return [www]
    if offset == 0:
        cn = f"https://cn.bing.com/images/search?q={q}&form=HDRSC2&first=1"
    else:
        cn = f"https://cn.bing.com/images/async?q={q}&first={offset}&count=35&mmasync=1"
    return [cn, f"https://cn.bing.com/images/async?q={q}&first={offset}&count=35&mmasync=1", www] if offset == 0 else [cn, www]


def _fetch_bing(q, market, offset, count):
    """按 _bing_urls 依次抓，返回第一个含结果的页面；全空返回最后一页（可能是空页）"""
    html, last_err = "", None
    for url in _bing_urls(q, market, offset, count):
        try:
            html = _fetch(url)
        except Exception as e:
            last_err = e
            continue
        if 'class="iusc' in html:
            return html
    if last_err and not html:
        raise last_err
    return html


def _pick(d, *names):
    """按优先级取第一个非空字段"""
    for n in names:
        v = d.get(n)
        if v not in (None, "", 0):
            return v
    return None


def _to_int(v):
    try:
        return int(float(str(v).strip()))
    except Exception:
        return 0


def _probe_size(url, timeout=6):
    """读图片头部字节量出真实宽高。

    Bing 的 m 属性里没有原图尺寸（实测只有 murl/turl/purl/t/desc），
    style 属性给的只是缩略图显示尺寸（不可靠）。所以真实尺寸只能靠探测。

    这里发 Range 请求只取前 64KB，够 JPEG/PNG/WebP 解析头部信息。
    注意：
      - 不能按 URL 后缀预筛。实测 `...jpg!detail808` 这类带后缀标记的 URL
        后缀检查会误判为非图片，但它实际能探测成功；CDN 图也常无后缀。
        是否为图片由 PIL 能否打开来判定，这才是可靠判据。
      - 相当一部分源站（pngtree 等）有防盗链，会对非浏览器请求返回 403。
        带上 Referer/Accept 能救回一部分，救不回就返回 0,0 由上层留空。
    """
    if not url:
        return 0, 0
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Referer": "https://www.bing.com/",
            "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
            "Range": "bytes=0-65535"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read(65536)
        if len(data) < 64:
            return 0, 0
        import io
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            return im.width, im.height
    except Exception:
        return 0, 0


_STOP = {"design", "poster", "inspiration", "reference", "image", "style",
         "the", "and", "for", "colors", "color", "scheme", "background",
         "light", "dark", "warm", "cold", "vivid", "saturated", "muted",
         "soft", "desaturated", "mid", "tone", "balanced", "infographic",
         "promotion", "campaign", "social", "media", "post", "banner",
         "logo", "detail", "page", "packaging", "illustration", "photography",
         "festival", "event", "invitation", "food", "kids", "medical",
         "education", "ecommerce", "shopping", "brand", "product"}


def split_words(s):
    """把查询串拆成有判别力的实义词（去掉停用词和过短词）。

    中文两字即成词（国潮/海报/包装），英文要 >2 才算词，所以阈值按语种分。
    """
    out = []
    for w in re.split(r"[\s,+]+", (s or "").lower()):
        if not w or w in _STOP:
            continue
        if re.search(r"[\u4e00-\u9fff]", w):
            if len(w) >= 2:
                out.append(w)
        elif len(w) > 2:
            out.append(w)
    return out


# 国内设计站点。
# 实测结论（别再想当然）：
#   1. Bing 图搜的 site: 语法无效 —— 搜 site:zcool.com.cn 回来的仍是昵图网。
#   2. 站点名当普通词加进查询有效，但**只在极简查询下**才灵：
#        "国潮 站酷"        → 站酷 6/12 条  ✓
#        "国潮 海报 站酷"    → 站酷 2/12 条
#        "国潮 站酷 设计作品" → 站酷 0 条      ✗
#      多加一个词就把站点名稀释掉了。所以站点引导查询只用「风格 + 站点名」。
#   3. 只有站酷能稳定定向召回；UI中国/优设/花瓣/设计癖受反爬和索引限制，
#      引导基本无效 —— 它们仍保留在表里用于「识别结果来自哪个站」。
# kind 用来在前端区分：社区/媒体的内容是作品，素材站的多是模板下载。
CN_SITES = [
    {"name": "站酷", "domain": "zcool.com.cn", "hint": "站酷", "kind": "社区"},
    {"name": "UI中国", "domain": "ui.cn", "hint": "", "kind": "社区"},
    {"name": "优设", "domain": "uisdc.com", "hint": "", "kind": "媒体"},
    {"name": "设计癖", "domain": "shejipi.com", "hint": "", "kind": "媒体"},
    {"name": "花瓣", "domain": "huaban.com", "hint": "", "kind": "社区"},
    {"name": "图虫", "domain": "tuchong.com", "hint": "", "kind": "图库"},
    {"name": "视觉中国", "domain": "vcg.com", "hint": "", "kind": "图库"},
    {"name": "昵图网", "domain": "nipic.com", "hint": "", "kind": "素材站"},
    {"name": "千图网", "domain": "58pic.com", "hint": "", "kind": "素材站"},
    {"name": "包图网", "domain": "ibaotu.com", "hint": "", "kind": "素材站"},
    {"name": "699pic", "domain": "699pic.com", "hint": "", "kind": "素材站"},
    {"name": "设图网", "domain": "shetu66.com", "hint": "", "kind": "素材站"},
]


# 模板站和商业图库。实测：不加平台引导时，中文搜索结果 50%~100% 来自这些站
# （昵图网、千库网、红动中国、包图网…），英文则是 iStock、Dreamstime、Freepik、Pngtree。
# 内容全是「可下载的同款模板 / 图库照片」，做不了灵感参考，一律过滤。
BLOCK_DOMAINS = (
    "nipic.com", "nipic.cn", "58pic.com", "ibaotu.com", "699pic.com", "588ku.com", "redocn.com",
    "shetu66.com", "90sheji.com", "ooopic.com", "16pic.com", "51yuansu.com", "tukuppt.com",
    "51miz.com", "ztupic.com", "hellorf.com", "vjshi.com", "pptv.com", "sccnn.com", "lanrentuku.com",
    "gaoding.com", "chuangkit.com", "designkit.cn", "canva.com", "canva.cn", "tuchong.com", "vcg.com",
    "freepik.com", "pngtree.com", "pikbest.com", "lovepik.com", "vecteezy.com", "shutterstock.com",
    "istockphoto.com", "gettyimages.com", "dreamstime.com", "alamy.com", "123rf.com",
    "depositphotos.com", "stock.adobe.com", "postermywall.com", "creativefabrica.com",
    "freevector.com", "envato.com", "templatemonster.com", "pixabay.com", "rawpixel.com",
    "aiyuzhou8.com", "stockcake.com", "2008php.com", "unsplash.com", "pexels.com", "sucai", "baotu",
    # 购物页、表情包站：商品白底图 / 表情图，做不了参考（2026-12 实测中文结果里占一半）
    "1688.com", "taobao.com", "tmall.com", "jd.com", "alibaba.com", "aliexpress.", "made-in-china.com",
    "amazon.", "etsy.com", "ebay.", "walmart.com", "temu.com", "qiubiaoqing.com", "fabiaoqing.com",
    "smzdm.com", "meituan.com", "dianping.com", "pinduoduo.com", "yangkeduo.com", "suning.com",
    "vip.com", "kaola.com", "dangdang.com", "goofish.com", "c2cc.cn", "baike.baidu.com", "health.baidu.com",
)
TEMPLATE_WORDS = ("模板", "素材", "psd", "源文件", "免抠", "矢量", "下载", "图片大全", "背景图",
                  "template", "vector", "mockup", "stock photo", "royalty")


def is_template(url, page="", desc=""):
    """来自模板站/图库，或标题写着「模板/素材/PSD」的结果"""
    host = ""
    for u in (page, url):
        try:
            host += " " + (urllib.parse.urlparse(u or "").hostname or "").lower()
        except Exception:
            pass
    if any(d in host for d in BLOCK_DOMAINS):
        return True
    t = (desc or "").lower()
    return any(w in t for w in TEMPLATE_WORDS)


def _site_of(url):
    """识别结果来自哪个站点，返回 {name, kind, host}；识别不出返回 None"""
    if not url:
        return None
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return None
    if not host:
        return None
    for s in CN_SITES:
        if host == s["domain"] or host.endswith("." + s["domain"]):
            return {"name": s["name"], "kind": s["kind"], "host": host, "cn": True}
    for s in SOURCES:
        if any(d in host for d in s["domains"]):
            return {"name": s["name"], "kind": "媒体" if s["group"] == "品牌案例" else "社区",
                    "host": host, "cn": s["lang"] == "cn", "sid": s["id"]}
    return {"name": host.replace("www.", ""), "kind": "其他", "host": host, "cn": host.endswith(".cn")}


def _relevant(desc, query, page="", must=None, exclude=None, relaxed=False):
    """相关性过滤：Bing 偶尔在结果里插入商业推荐（如搜海报返回汽车配件）。

    注意：查询词里含色板描述（"warm red gold color scheme"）这类词，
    它们不会出现在结果标题里，不能拿来判相关 —— 只用风格/场景/类型这类
    实义词做匹配。

    must：用户追加的关键词。这些词是用户的明确限定，必须全部命中；
    而原风格词只要求命中一半。这样「追加关键词」是收窄而不是把结果清空
    —— 若两者用同一标准，词越多越难通过，追加一个词结果就归零。

    exclude：用户明确不要的东西（如「不要卡通」），命中即剔除。

    relaxed：中文路用。中文查询词是分类标签直译，Bing 中文结果本身相关性
    就高（实测召回的全是国内设计站），再要求「命中一半实义词」只会误杀
    —— 中文分词不可靠，标题措辞也千差万别。所以中文路只做 must/exclude。
    """
    text = (desc or "").lower() + " " + (page or "").lower()
    for w in (exclude or []):
        if w and w in text:
            return False
    for w in (must or []):
        if w not in text:
            return False
    if relaxed:
        return True
    qwords = split_words(query)
    if not qwords:
        return True
    hits = sum(1 for w in qwords if w in text)
    # 至少命中三分之一实义词（原先要求一半：查询一长，英文路几乎全被误杀）
    return hits >= max(1, len(qwords) // 3)


def _parse_page(html, query, results, seen, count, must=None, exclude=None,
                via_tag=None, relaxed=False):
    """解析一页 Bing 结果页，追加到 results，返回新增条数"""
    added = 0
    # 逐个抓 <a ... class="iusc..."> 标签，再从标签内解析 m="{...}"
    # 注意：循环变量不能叫 tag —— 会覆盖掉传入的 via_tag 参数
    for mt in re.finditer(r'<a[^>]*class="iusc[^"]*"[^>]*>', html):
        raw = mt.group(0)
        m = re.search(r'\bm="(\{.*?\})"', raw, re.S)
        if not m:
            continue
        blob = m.group(1)
        # HTML 属性里的 JSON 被转义过
        blob = (blob.replace("&quot;", '"').replace("&amp;", "&")
                .replace("&#39;", "'").replace("&lt;", "<").replace("&gt;", ">"))
        try:
            d = json.loads(blob)
        except Exception:
            continue

        murl = _pick(d, "murl", "imgurl", "src")
        if not murl or murl in seen:
            continue
        seen.add(murl)

        turl = _pick(d, "turl", "thumburl") or murl
        # 实测 Bing 的 m 属性里没有尺寸字段（只有 murl/turl/purl/t/desc），
        # style 里的 width/height 只是缩略图显示尺寸，不是原图尺寸。
        # 所以这里不猜、不填假值：尺寸一律留给 _probe_size 探测，探不到就留 0，
        # 前端遇到 0 不显示尺寸标签。宁可留空，也不要拿缩略图尺寸冒充原图。
        w = h = 0
        desc = _pick(d, "t", "desc", "t1", "title") or ""
        page = _pick(d, "purl", "purlb", "pageurl") or ""

        # 相关性过滤：剔除 Bing 插入的商业推荐/广告
        if not _relevant(desc, query, page, must, exclude, relaxed):
            continue
        # 模板站 / 图库：设计师要的是灵感，不是可下载的模板（任何搜索都不要）
        if is_template(murl, page, desc):
            continue

        results.append({
            "url": murl,
            "thumb": turl,
            "w": w,
            "h": h,
            "desc": str(desc)[:90],
            "page": page,
            "source": _site_of(page or murl),
            "via": via_tag or "",
        })
        added += 1
        if len(results) >= count:
            break

    # 兜底：若 iusc 解析不出，扫整页里的 murl
    if not results:
        for mm in re.finditer(r'\\?"murl\\?"\s*:\s*\\?"(https?://[^"\\]+)', html):
            u = mm.group(1)
            if u in seen or is_template(u):
                continue
            seen.add(u)
            results.append({"url": u, "thumb": u, "w": 0, "h": 0,
                            "desc": "", "page": "",
                            "source": _site_of(u), "via": via_tag or ""})
            added += 1
            if len(results) >= count:
                break
    return added


# 最近一次 search_images 的失败原因（空串=正常）。供上层区分
# 「真的没结果」和「请求失败」—— 两者不能混为一谈。
LAST_ERROR = {"msg": ""}


def search_images(query, count=24, first=0, must=None, exclude=None,
                  market="en-US", tag=None, probe=True, err=None):
    """Bing 图搜，返回 [{url, thumb, w, h, desc, page, source, via}]

    单页解析 + 相关性过滤；若过滤后数量不足，自动翻页补取（最多 3 页）。
    market：en-US 召回国际站，zh-CN 召回国内站。
    err：传入 list 时，抓取失败原因写进该 list（并发场景下不能共用模块级
         LAST_ERROR，否则各线程会互相覆盖）。
    """
    LAST_ERROR["msg"] = ""
    if not query or not query.strip():
        return []
    q = urllib.parse.quote(query.strip())
    results = []
    seen = set()

    for page_no in range(3):
        if len(results) >= count:
            break
        try:
            html = _fetch_bing(q, market, first + page_no * 35, count * 3)
        except Exception as e:
            # 抓取失败：如实记录，绝不静默当「没有结果」
            msg = f"{type(e).__name__}: {e}"
            LAST_ERROR["msg"] = msg
            if err is not None:
                err.append(msg)
            break
        added = _parse_page(html, query, results, seen, count, must, exclude,
                            tag, market.startswith("zh"))
        if added == 0:
            break

    # 回填真实原图尺寸：并发探测图片头部。
    # 源站防盗链（403）很常见，探不到就保持 0，前端不显示尺寸标签。
    if probe:
        probe_sizes(results)
    return results


def probe_sizes(results, workers=8):
    """并发探测原图真实尺寸（防盗链 403 很常见，探不到就保持 0，前端不显示）"""
    todo = [r for r in results if not r.get("real_size")]
    if not todo:
        return results
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=workers) as ex:
        sizes = list(ex.map(lambda r: _probe_size(r["url"], timeout=4), todo))
    for r, (w, h) in zip(todo, sizes):
        if w and h:
            r["w"], r["h"] = w, h
            r["real_size"] = True
    return results


def fetch_thumb(url, timeout=6, max_bytes=2_000_000):
    """下载一张结果缩略图（Bing 的 tse*.mm.bing.net 缩略图稳定、无防盗链），返回 PIL.Image 或 None。
    用于视觉重排序：拿候选图和原图比 CLIP 向量。"""
    if not url or not url.startswith(("http://", "https://")):
        return None
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Referer": "https://www.bing.com/",
            "Accept": "image/avif,image/webp,image/*,*/*;q=0.8"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read(max_bytes + 1)
        if len(data) > max_bytes or len(data) < 64:
            return None
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.load()
        return im.convert("RGB")
    except Exception:
        return None


def build_query_cn(clip_dim, extra=""):
    """由分类结果生成中文查询词（召回国内设计站）。

    实测：中文词 + zh-CN 市场返回的几乎全是国内站点；英文词只回国际站。
    """
    if isinstance(clip_dim, str):
        try:
            clip_dim = json.loads(clip_dim)
        except Exception:
            clip_dim = {}
    parts = []
    if clip_dim:
        lang = clip_dim.get("设计语言") or []
        typ = clip_dim.get("类型") or []
        scene = clip_dim.get("场景") or []
        # 「极简」是万金油描述符，中文语境下噪声更大，同样剔除
        for x in lang[:2]:
            if x[0] != "极简":
                parts.append(x[0])
        if typ:
            parts.append(typ[0][0].replace("/VI", ""))
        if scene:
            parts.append(scene[0][0])
    if extra:
        parts.append(extra)
    parts.append("设计")
    return " ".join(p for p in parts if p)


def top_lang_cn(clip_dim):
    """取设计语言第一名（中文），供站点引导拼极简查询用。

    跳过「极简」：它是 CLIP 里的万金油描述符，容易误判（见 build_query）。
    """
    if isinstance(clip_dim, str):
        try:
            clip_dim = json.loads(clip_dim)
        except Exception:
            clip_dim = {}
    lang = (clip_dim or {}).get("设计语言") or []
    for x in lang:
        if x and x[0] != "极简":
            return x[0]
    return lang[0][0] if lang else ""


def search_multi(query_en, query_cn="", count=24, must=None, must_cn=None,
                 exclude=None, exclude_cn=None, cn=True, sites=True, lang_cn="", probe=True):
    """多路并发搜索后合并去重：国际站 + 国内站 + 站点引导。

    三路各取一部分再交错合并，避免单一路线把结果占满。
    每条结果带 via 标记（en / cn / site:<站点名>）和 source（来源站点）。
    返回 (results, errors)。
    """
    from concurrent.futures import ThreadPoolExecutor
    jobs = multi_jobs(query_en, query_cn, count, must, must_cn, exclude, exclude_cn, cn, sites, lang_cn, probe)
    merged, seen, errors = [], set(), []
    buckets = {}

    def run(item):
        name, kw = item
        e = []
        try:
            out = search_images(err=e, **kw)
        except Exception as ex:
            return name, [], [f"{type(ex).__name__}: {ex}"]
        return name, out, e

    with ThreadPoolExecutor(max_workers=min(8, len(jobs) or 1)) as ex:
        for name, out, errs in ex.map(run, jobs):
            if errs and not out:
                errors.append(f"{name}: {errs[0]}")
            if out:
                buckets[name] = out

    # 交错合并：各路轮流出一条。
    # 不能简单拼完再截断 —— en+cn 两路就能占满 count，
    # 站点引导（社区站，质量最高）会被整路挤掉。
    order = [n for n, _ in jobs if n in buckets]
    i = 0
    while len(merged) < count:
        progressed = False
        for name in order:
            lst = buckets[name]
            if i >= len(lst):
                continue
            progressed = True
            r = lst[i]
            if r["url"] not in seen:
                seen.add(r["url"])
                merged.append(r)
                if len(merged) >= count:
                    break
        if not progressed:
            break
        i += 1
    return merged, errors


def multi_jobs(query_en, query_cn="", count=24, must=None, must_cn=None,
               exclude=None, exclude_cn=None, cn=True, sites=True, lang_cn="", probe=True):
    """找同类的各路搜索任务（国际站 / 国内站 / 站点引导），用 run_job 执行"""
    jobs = []
    per = max(8, count // 2)
    if query_en:
        jobs.append(("en", dict(query=query_en, count=per, must=must, exclude=exclude,
                                market="en-US", tag="en", probe=probe)))
    if cn and query_cn:
        jobs.append(("cn", dict(query=query_cn, count=per, must=must_cn, exclude=exclude_cn,
                                market="zh-CN", tag="cn", probe=probe)))
        if sites and lang_cn:
            # 站点引导：必须用极简查询「风格 + 站点名」，
            # 多加词会把站点名稀释掉（实测见 CN_SITES 注释）
            for s in CN_SITES:
                if not s["hint"]:
                    continue
                jobs.append((f"site:{s['name']}", dict(
                    query=f"{lang_cn} {s['hint']}", count=max(8, count // 4), must=must_cn,
                    exclude=exclude_cn, market="zh-CN", tag=f"site:{s['name']}", probe=probe)))

    return jobs


def _palette_query(palette):
    """由色板生成色彩描述词，让搜索不只依赖分类标签。

    分类可能判错（CLIP 零样本对风格名把握有限），但颜色是量出来的、不会错。
    把颜色特征写进查询词，Bing 能靠视觉线索命中相似风格的参考图。
    """
    if not palette:
        return ""
    ws = sum(c.get("pct", 0) for c in palette) or 1
    avg_s = sum(c.get("s", 0) * c.get("pct", 0) for c in palette) / ws
    avg_l = sum(c.get("l", 0) * c.get("pct", 0) for c in palette) / ws
    warm = 0.0
    cold = 0.0
    for c in palette:
        h = c.get("h", 0)
        if c.get("s", 0) < 0.15:
            continue
        if h < 55 or h > 330:
            warm += c.get("pct", 0)
        elif 160 < h < 270:
            cold += c.get("pct", 0)
    parts = []
    if avg_s >= 0.55:
        parts.append("vivid saturated colors")
    elif avg_s >= 0.30:
        parts.append("muted mid-tone colors")
    else:
        parts.append("soft desaturated palette")
    if avg_l < 0.35:
        parts.append("dark background")
    elif avg_l > 0.65:
        parts.append("light background")
    if warm > cold * 1.4:
        parts.append("warm red gold color scheme")
    elif cold > warm * 1.4:
        parts.append("cool blue color scheme")
    else:
        parts.append("balanced color scheme")
    return " ".join(parts)


def build_query(clip_dim, keywords="", palette=None):
    """由分类结果生成主查询词（风格 + 场景 + 类型 + 用户关键词）。

    色板描述不放进主查询 —— 它会稀释风格词的权重。
    色板作为「补充查询」单独用（见 build_palette_query），
    主查询结果不够时再用补充查询补齐并去重。
    """
    if isinstance(clip_dim, str):
        try:
            clip_dim = json.loads(clip_dim)
        except Exception:
            clip_dim = {}
    parts = []
    langs = []
    if clip_dim:
        scene = clip_dim.get("场景") or []
        typ = clip_dim.get("类型") or []
        lang = clip_dim.get("设计语言") or []
        if scene:
            parts.append(_scene_en(scene[0][0]))
        if typ:
            parts.append(_type_en(typ[0][0]))
        for x in lang[:2]:
            v = _lang_en(x[0])
            if v:
                langs.append(v)
    # 「极简」在 CLIP 里容易误判（万金油描述符），对搜索是噪声，剔除
    langs = [w for w in langs if w != "minimalist design"]
    parts.extend(langs)
    kw = (keywords or "").strip()
    if kw:
        parts.insert(0, kw)   # 用户关键词优先级最高
    return " ".join(p for p in parts if p) or "graphic design"


def build_palette_query(palette, clip_dim=None):
    """色板补充查询：只描述视觉特征，用于主查询结果不足时补齐"""
    pq = _palette_query(palette)
    if not pq:
        return ""
    typ = ""
    if clip_dim:
        t = clip_dim.get("类型") or []
        if t:
            typ = _type_en(t[0][0])
    return " ".join(x for x in [typ, pq] if x)


_EN = {
    "极简": "minimalist design", "新中式": "chinese style design", "国潮": "guochao design",
    "日系": "japanese style design", "孟菲斯": "memphis design", "酸性设计": "acid graphic design",
    "3D渲染": "3d render", "手绘涂鸦": "hand drawn illustration", "故障风": "glitch art design",
    "孟塞尔": "typography poster", "水彩": "watercolor illustration", "像素风": "pixel art",
    "蒸汽波": "vaporwave aesthetic", "轻奢": "luxury design", "可爱插画风": "kawaii illustration",
    "商务风": "corporate design", "大字报": "bold typography poster",
    "电商促销": "e-commerce promotion", "品牌宣传": "brand campaign poster", "节日热点": "festival poster",
    "社交媒体": "social media post design", "产品介绍": "product infographic", "活动邀请": "event poster",
    "餐饮美食": "food poster design", "母婴儿童": "kids illustration", "健康医疗": "medical design",
    "教育文化": "education poster",
    "海报": "poster design", "UI界面": "ui design", "详情页": "product detail page",
    "Banner": "banner design", "Logo/VI": "logo design", "插画": "illustration art",
    "摄影": "photography", "包装": "packaging design",
    "实拍摄影": "photography", "产品图": "product photography", "电商主图": "ecommerce product image",
    "产品详情页": "product detail page", "信息图表": "infographic", "PPT/文档": "presentation slide",
    "截图": "", "其他": "",
    "科技感": "futuristic tech design", "复古": "retro vintage design", "自然清新": "fresh natural style",
    "写实无明显风格": "", "美妆个护": "cosmetics", "科技数码": "tech gadget", "家居生活": "home lifestyle",
}

# 这些类型本身不是「设计风格」的载体，风格标签对它们多半是硬套的
_NON_DESIGN_TYPES = {"实拍摄影", "产品图", "截图", "PPT/文档", "其他"}


def _dedupe_words(*phrases):
    """拼查询词并去重（按词），避免「packaging design gift box packaging」这种堆叠"""
    seen, out = set(), []
    for ph in phrases:
        for w in (ph or "").split():
            k = w.lower()
            if k in seen:
                continue
            seen.add(k)
            out.append(w)
    return " ".join(out)


def _confident(rows, th=75):
    """取置信度达标的标签（CLIP 领先不明显时给 62，这类不进检索词）"""
    return [r[0] for r in (rows or []) if r and len(r) > 1 and r[1] >= th]


def plan_queries(clip_dim, ai=None, dec=None):
    """决定三路检索词：返回 (query_en, query_cn, site_seed, how)。

    优先级：用户补充说明（拆解结果）> 识图大模型给的关键词 > 分类标签。
    旧实现的问题：永远用「设计语言」标签拼词，而标签是在固定词表里硬选的
    ——实拍照片、详情页也会被分到「国潮」之类，于是什么图都搜成同一种风格。
    现在：
      - 有大模型关键词就直接用（它描述的是这张图本身）
      - 只有 CLIP 时，风格标签必须置信度达标才用；实拍/截图类不带风格词
      - 用户补充说明里指定了类型，就不再用图片的类型
    """
    if isinstance(clip_dim, str):
        try:
            clip_dim = json.loads(clip_dim)
        except Exception:
            clip_dim = {}
    clip_dim = clip_dim or {}
    ai = ai or {}
    typ = (clip_dim.get("类型") or [[""]])[0][0]
    styles = [x for x in _confident(clip_dim.get("设计语言"), 70 if ai else 78)
              if x not in ("极简", "写实无明显风格")]
    if typ in _NON_DESIGN_TYPES and not ai:
        styles = []
    scene = _confident(clip_dim.get("场景"), 70 if ai else 78)

    if ai.get("关键词_en") or ai.get("关键词_cn"):
        en_img = " ".join(ai.get("关键词_en", [])[:2])
        cn_img = " ".join(ai.get("关键词_cn", [])[:2])
        how = "识图模型关键词"
    else:
        en_img = _dedupe_words(*[_EN.get(x, "") for x in styles[:1] + [typ] + scene[:1]])
        cn_img = " ".join([x for x in styles[:1]] + ([typ.replace("/VI", "")] if typ and typ != "其他" else [])
                          + scene[:1])
        how = "分类标签"
    site_seed = (ai.get("关键词_cn") or [""])[0] if ai.get("关键词_cn") else (styles[0] if styles else "")

    if dec and (dec.get("en") or dec.get("cn")):
        # 用户的话是主意图；图片只贡献风格/配色，不再贡献类型（避免「海报」压过用户说的「包装」）
        style_en = _dedupe_words(*[_EN.get(x, "") for x in styles[:1]])
        style_cn = " ".join(styles[:1])
        q_en = _dedupe_words((dec.get("en") or [""])[0], style_en)
        q_cn = _dedupe_words((dec.get("cn") or [""])[0], style_cn)
        seed = (dec.get("风格") or dec.get("类型") or [site_seed])[0]
        return q_en or en_img, q_cn or cn_img, seed, "补充说明 + " + how
    # 标签拼出来的中文词太短，补「设计」收敛到设计站；模型关键词本身已具体，不再加
    cn_q = cn_img if how == "识图模型关键词" else (cn_img + " 设计").strip()
    return en_img or "graphic design", cn_q, site_seed, how



def _lang_en(s):
    return _EN.get(s, "")


def _scene_en(s):
    return _EN.get(s, "")


def _type_en(s):
    return _EN.get(s, "")


# ───────────────────────── 找灵感：按风格搜，不按内容搜 ─────────────────────────
#
# 旧做法用「描述这张图内容」的词去搜（「有机鸡蛋海报 绿壳鸡蛋宣传」），回来的全是
# 同品类的模板。设计师要的是「风格像、内容不同」的品牌作品。实测（每条 30 张）：
#   "蓝天 产品摄影 广告大片"                     昵图网等模板站 28/30
#   "minimal still life product photography behance"   Behance 30/30，模板 0
#   "organic farm food branding behance"               Behance 30/30，模板 0
#   "产品 静物 摄影 花瓣网"                       花瓣 30/30，模板 0
#   "田园 自然 食品 品牌 小红书"                  FoodTalks/SocialBeta 等品牌案例媒体，模板 0
#   "hand holding bottle blue sky behance"             图库 22/30 —— 写了具体物体，平台词就被稀释
# 结论：风格词要抽象（做法/色调/氛围），再带上平台名；具体物体和「海报」这类词会把结果拉回模板站。
# 可选的灵感来源站。都走 Bing 图搜：查询词 = 风格词 + 引导词。
# 每个站的引导词都实测过（3 组风格词 × 30 张，看结果里有多少真的来自该站）：
#   花瓣 92%  Dribbble 89%  Behance 87%  广告门 94%  Fubiz 64%  Pinterest 64%  古田路9号 58%
#   普象 44%  站酷 36%  TOPYS 35%  数英 33%  The Dieline 28%  SocialBeta 28%  优设 26%  Abduzeedo 22%
#   Mobbin 32%（只有 UI）
# 测过但 Bing 几乎没收录、换什么引导词都 <2% 的（所以没加）：It's Nice That、Savee、Cosmos、
#   Are.na、Fonts In Use、Pentagram、UI中国、设计癖、小红书（小红书原帖图不在 Bing 索引里）。
# phrases：用几条灵感词各搜一次（高命中的大站用 2 条，召回更多）。
SOURCES = [
    {"id": "behance", "name": "Behance", "lang": "en", "hint": "behance", "domains": ["behance.net"],
     "group": "国际", "desc": "全球设计师作品集，品牌 / 摄影 / 插画最全", "default": True, "phrases": 2, "hit": 87},
    {"id": "dribbble", "name": "Dribbble", "lang": "en", "hint": "dribbble", "domains": ["dribbble.com"],
     "group": "国际", "desc": "设计师作品集，插画 / 图标 / UI / 品牌小稿", "default": True, "phrases": 1, "hit": 89},
    {"id": "pinterest", "name": "Pinterest", "lang": "en", "hint": "pinterest", "domains": ["pinterest."],
     "group": "国际", "desc": "灵感收藏，摄影和氛围图多", "default": True, "phrases": 1, "hit": 64},
    {"id": "fubiz", "name": "Fubiz", "lang": "en", "hint": "fubiz", "domains": ["fubiz.net"],
     "group": "国际", "desc": "法国创意媒体，摄影 / 艺术 / 广告精选", "default": False, "phrases": 1, "hit": 64},
    {"id": "dieline", "name": "The Dieline", "lang": "en", "hint": "thedieline", "domains": ["thedieline.com", "dieline.com"],
     "group": "国际", "desc": "包装设计权威媒体", "default": False, "phrases": 1, "hit": 28},
    {"id": "abduzeedo", "name": "Abduzeedo", "lang": "en", "hint": "abduzeedo", "domains": ["abduzeedo.com"],
     "group": "国际", "desc": "品牌 / 平面 / 3D 设计精选", "default": False, "phrases": 1, "hit": 22},
    {"id": "mobbin", "name": "Mobbin", "lang": "en", "hint": "mobbin", "domains": ["mobbin.com"],
     "group": "国际", "desc": "真实 App 界面截图库（只适合找 UI）", "default": False, "phrases": 1, "hit": 32},
    {"id": "huaban", "name": "花瓣", "lang": "cn", "hint": "花瓣网", "domains": ["huaban.com"],
     "group": "国内", "desc": "国内最大的灵感采集站，含大量小红书 / 品牌原图", "default": True, "phrases": 2, "hit": 92},
    {"id": "zcool", "name": "站酷", "lang": "cn", "hint": "站酷", "domains": ["zcool.com.cn"],
     "group": "国内", "desc": "国内设计师作品社区", "default": True, "phrases": 1, "hit": 36},
    {"id": "gtn9", "name": "古田路9号", "lang": "cn", "hint": "古田路9号 作品", "domains": ["gtn9.com"],
     "group": "国内", "desc": "品牌创意作品平台，VI / 包装 / 海报质量高", "default": True, "phrases": 1, "hit": 58},
    {"id": "puxiang", "name": "普象", "lang": "cn", "hint": "普象", "domains": ["puxiang.com"],
     "group": "国内", "desc": "工业 / 产品 / 包装设计", "default": False, "phrases": 1, "hit": 44},
    {"id": "digitaling", "name": "数英", "lang": "cn", "hint": "数英", "domains": ["digitaling.com"],
     "group": "品牌案例", "desc": "品牌营销案例库，campaign 主视觉", "default": True, "phrases": 1, "hit": 33},
    {"id": "topys", "name": "TOPYS", "lang": "cn", "hint": "topys", "domains": ["topys.cn"],
     "group": "品牌案例", "desc": "创意内容平台，广告和设计案例", "default": False, "phrases": 1, "hit": 35},
    {"id": "adquan", "name": "广告门", "lang": "cn", "hint": "adquan 广告门", "domains": ["adquan.com"],
     "group": "品牌案例", "desc": "广告行业媒体，品牌 campaign 案例", "default": False, "phrases": 1, "hit": 94},
    {"id": "socialbeta", "name": "SocialBeta", "lang": "cn", "hint": "socialbeta", "domains": ["socialbeta.com"],
     "group": "品牌案例", "desc": "品牌营销案例（含大量小红书 / 社媒案例）", "default": False, "phrases": 1, "hit": 28},
    {"id": "uisdc", "name": "优设", "lang": "cn", "hint": "优设网", "domains": ["uisdc.com"],
     "group": "国内", "desc": "设计教程与作品赏析", "default": False, "phrases": 1, "hit": 26},
]
SOURCE_IDS = {s["id"] for s in SOURCES}
DEFAULT_SOURCES = [s["id"] for s in SOURCES if s["default"]]


def public_sources():
    """给前端的站点列表（不含引导词等内部细节）"""
    return [{k: s[k] for k in ("id", "name", "lang", "group", "desc", "default", "hit")} for s in SOURCES]


# 花瓣 / 站酷为什么不直连它们自己的搜索：
#   花瓣的搜索接口免登录能用，但图片有防盗链（不带花瓣来源头一律 567），在本应用里显示不出来；
#   站酷的搜索结果走 /p1/ 接口，robots.txt 明确禁止抓取。
# 所以都走 Bing 定向：结果图用 Bing 自己的缩略图显示，点开跳原帖。

_STYLE_CN = {
    "新中式": "新中式", "国潮": "国潮", "日系": "日系 低饱和", "孟菲斯": "孟菲斯 撞色", "酸性设计": "酸性 镭射",
    "3D渲染": "3D渲染", "手绘涂鸦": "手绘插画", "故障风": "故障风 赛博", "大字报": "大字排版",
    "水彩": "水彩插画", "像素风": "像素风", "蒸汽波": "蒸汽波 霓虹", "轻奢": "轻奢 质感",
    "可爱插画风": "可爱插画", "商务风": "商务 简洁", "科技感": "科技感", "复古": "复古",
    "自然清新": "自然清新",
}
_STYLE_EN = {
    "新中式": "modern chinese aesthetic", "国潮": "chinese trendy guochao", "日系": "japanese minimal muted",
    "孟菲斯": "memphis colorful", "酸性设计": "acid graphic", "3D渲染": "3d render", "手绘涂鸦": "hand drawn",
    "故障风": "glitch cyber", "大字报": "bold typography", "水彩": "watercolor", "像素风": "pixel art",
    "蒸汽波": "vaporwave neon", "轻奢": "luxury elegant", "可爱插画风": "cute illustration",
    "商务风": "clean corporate", "科技感": "futuristic tech", "复古": "retro vintage", "自然清新": "fresh natural",
}
_TYPE_TECH = {  # 类型 → 表现形式（不带品类）
    "实拍摄影": ("摄影", "photography"), "产品图": ("产品静物摄影", "product still life photography"),
    "电商主图": ("产品摄影", "product photography"), "产品详情页": ("产品摄影", "product photography"),
    "海报": ("品牌视觉", "brand visual"), "Banner": ("品牌视觉", "brand visual"),
    "插画": ("插画", "illustration"), "包装": ("包装", "packaging"), "Logo/VI": ("品牌VI", "brand identity"),
    "UI界面": ("界面", "ui"), "信息图表": ("信息图", "infographic"),
}


def _palette_words(palette):
    """色板 → (中文色调词, 英文色调词)"""
    en = _palette_query(palette)
    if not en:
        return "", ""
    cn = []
    if "vivid" in en: cn.append("高饱和")
    elif "soft" in en: cn.append("低饱和")
    if "dark background" in en: cn.append("暗调")
    elif "light background" in en: cn.append("明亮")
    if "warm" in en: cn.append("暖色")
    elif "cool" in en: cn.append("冷色 蓝调")
    short_en = en.replace(" color scheme", "").replace(" colors", "").replace(" palette", "").replace(" background", "")
    return " ".join(cn), short_en


def _clean(phrase):
    """去掉会把结果拉回模板站的词"""
    bad = ("海报", "模板", "素材", "设计", "背景", "poster", "template", "design", "background")
    ws = [w for w in (phrase or "").split() if not any(b in w.lower() for b in bad)]
    return " ".join(ws)


_SUBJ_TYPES = {"实拍摄影", "产品图", "电商主图", "产品详情页", "海报", "Banner", "包装"}
_SUBJ_TAIL_CN = ("产品摄影", "静物摄影", "场景摄影", "产品拍摄", "产品图", "品牌海报", "主题海报", "海报",
                 "静物", "摄影", "实拍", "展示", "产品", "场景")
_SUBJ_ADJ = {"fresh", "warm", "soft", "minimal", "cozy", "natural", "clean", "luxury", "elegant", "cute",
             "modern", "vintage", "pastel", "bright", "dark", "simple", "premium", "organic"}
_SUBJ_TAIL_EN = ("product photography", "still life photography", "product photo", "product shot",
                 "brand poster", "photography", "still life", "photo", "display", "product")


def subject_of(clip_dim, ai):
    """画面主体（香水瓶 / 鲜牛乳 / 护发精油…）：(中文, 英文)，拿不到返回 ("", "")。

    只给实拍、产品、海报类素材用：灵感词只描述风格（「暖调晨光 静物美食摄影」），
    不带主体去搜，牛奶瓶会搜出火锅、披萨 —— 这就是「货不对板」的主因。
    识图结果里有「主体_cn/en」就用；旧素材从第一个关键词里剥掉「产品摄影」之类的后缀和品牌英文名。"""
    ai = ai or {}
    if isinstance(clip_dim, str):
        try:
            clip_dim = json.loads(clip_dim)
        except Exception:
            clip_dim = {}
    typ = ((clip_dim or {}).get("类型") or [[""]])[0][0]
    if typ not in _SUBJ_TYPES and not ai.get("主体_cn"):
        return "", ""
    cn = (ai.get("主体_cn") or "").strip()
    en = (ai.get("主体_en") or "").strip()
    if not cn:
        k = (ai.get("关键词_cn") or [""])[0] or ""
        if re.search(r"[\u4e00-\u9fff]", k):
            k = re.sub(r"[A-Za-z][A-Za-z0-9&'·.\- ]*", "", k).strip()   # 去掉 chillmore 这类品牌名
        for t in _SUBJ_TAIL_CN:
            if k.endswith(t) and len(k) > len(t) + 1:
                k = k[: -len(t)]
                break
        cn = k if 2 <= len(k) <= 8 else ""
    if not en:
        k = ((ai.get("关键词_en") or [""])[0] or "").lower().strip()
        for t in _SUBJ_TAIL_EN:
            if k.endswith(" " + t):
                k = k[: -len(t) - 1]
                break
        en = k if 1 <= len(k.split()) <= 4 else ""
    # 打头的形容词会把结果带偏（fresh milk → HelloFresh 生鲜盒；warm → 壁炉客厅）
    ws = en.split()
    while len(ws) > 1 and ws[0] in _SUBJ_ADJ:
        ws = ws[1:]
    return cn, " ".join(ws)


_DRIFT = ("美食", "food", "人像", "portrait", "风光", "landscape")


def _anchor(subject, phrase, keep):
    """主体 + 风格短语的前 keep 个词（站点引导只在短查询下有效，见 CN_SITES 注释）"""
    if not subject:
        return phrase
    ws = [w for w in phrase.split() if w not in subject and subject not in w
          and not any(d in w.lower() for d in _DRIFT)]
    return " ".join([subject] + ws[:keep])


def plan_inspiration(clip_dim, ai=None, dec=None, palette=None):
    """找灵感用的风格词：返回 (en_list, cn_list, how)。

    优先级：用户补充说明（意图）+ 图片风格 > 识图模型灵感词 > 分类标签 + 色板推出来的风格词。
    """
    if isinstance(clip_dim, str):
        try:
            clip_dim = json.loads(clip_dim)
        except Exception:
            clip_dim = {}
    clip_dim, ai = clip_dim or {}, ai or {}
    en = [_clean(x) for x in (ai.get("灵感词_en") or []) if _clean(x)]
    cn = [_clean(x) for x in (ai.get("灵感词_cn") or []) if _clean(x)]
    how = "识图模型灵感词"
    if not en and not cn:
        typ = (clip_dim.get("类型") or [[""]])[0][0]
        styles = [x for x in _confident(clip_dim.get("设计语言"), 70)
                  if x in _STYLE_CN and not (typ in _NON_DESIGN_TYPES and not ai)]
        tech_cn, tech_en = _TYPE_TECH.get(typ, ("品牌视觉", "brand visual"))
        pal_cn, pal_en = _palette_words(palette)
        s_cn = _STYLE_CN.get(styles[0], "") if styles else ""
        s_en = _STYLE_EN.get(styles[0], "") if styles else ""
        cn = [" ".join(x for x in (s_cn, pal_cn, tech_cn) if x), " ".join(x for x in (s_cn or pal_cn, "品牌 广告大片") if x)]
        en = [" ".join(x for x in (s_en, pal_en, tech_en) if x), " ".join(x for x in (s_en or pal_en, "branding campaign") if x)]
        how = "分类标签 + 色板"
    if dec and (dec.get("en") or dec.get("cn")):
        # 用户的话是主意图（如「春节」「包装」），图片贡献做法和色调
        u_en, u_cn = _clean((dec.get("en") or [""])[0]), _clean((dec.get("cn") or [""])[0])
        en = [_dedupe_words(u_en, " ".join(x.split()[:3])) for x in en[:2]] or [u_en]
        cn = [_dedupe_words(u_cn, " ".join(x.split()[:2])) for x in cn[:2]] or [u_cn]
        how = "补充说明 + " + how
    en = [x for x in en if x][:3] or ["brand campaign"]
    cn = [x for x in cn if x][:3] or ["品牌视觉"]
    # 用户写了补充说明就以它为准；否则把主体锚进风格词
    s_cn, s_en = ("", "") if dec else subject_of(clip_dim, ai)
    if s_cn or s_en:
        cn = [_anchor(s_cn, x, 2) for x in cn] if s_cn else cn
        en = [_anchor(s_en, x, 2) for x in en] if s_en else en
        how += f" + 主体「{s_cn or s_en}」"
    return en, cn, how


def open_jobs(en_list, cn_list, count, must=None, must_cn=None, exclude=None, exclude_cn=None, cn=True,
              subject=("", "")):
    """站外补充：不带站点引导，直接全网搜「主体 + 风格」，靠视觉相似度和品牌作品分排序。
    Bing 现在基本不认站点引导词和 site: 语法（2026-12 实测 Behance/Pinterest/花瓣/数英定向后都是 0 张），
    只靠所选站点凑不够数，就用这一路补。"""
    # 全网搜时只带主体 + 一个风格词 + 「产品摄影 / 品牌」：再长 Bing 会退化成按单词匹配，
    # 购物页、新闻配图大量混进来
    def short(ph, n, tail):
        ws = ph.split()
        return " ".join(ws[:n] + [tail]) if ws else tail
    jobs = []
    for ph in en_list[:2]:
        q = short(ph, 4, "photography")
        jobs.append((f"站外·{q}", dict(query=q, count=count, must=must, exclude=exclude,
                                        market="en-US", tag="站外", probe=False, relaxed=True)))
    if cn:
        for ph in cn_list[:2]:
            q = short(ph, 2, "品牌摄影")
            jobs.append((f"站外·{q}", dict(query=q, count=count, must=must_cn, exclude=exclude_cn,
                                            market="zh-CN", tag="站外", probe=False, relaxed=True)))
    # 只用主体搜一路「静物 / 产品摄影」：召回最稳，风格交给视觉相似度去挑
    s_cn, s_en = subject
    if s_en:
        q = f"{s_en} still life photography"
        jobs.append((f"站外·{q}", dict(query=q, count=count, must=must, exclude=exclude,
                                        market="en-US", tag="站外", probe=False, relaxed=True)))
    if s_cn and cn:
        q = f"{s_cn} 静物摄影"
        jobs.append((f"站外·{q}", dict(query=q, count=count, must=must_cn, exclude=exclude_cn,
                                        market="zh-CN", tag="站外", probe=False, relaxed=True)))
    return jobs


def search_inspiration(en_list, cn_list, count=24, must=None, must_cn=None,
                       exclude=None, exclude_cn=None, cn=True, probe=True, per_page=2, sources=None):
    """按平台分路搜风格参考（见 SOURCES），交错合并；同一作品页最多取 per_page 张
    （Behance 一个项目会贡献十几张同组图）。返回 (results, errors)。"""
    from concurrent.futures import ThreadPoolExecutor
    jobs = inspiration_jobs(en_list, cn_list, count, must, must_cn, exclude, exclude_cn, cn, probe, sources)
    return _merge_jobs(jobs, count, per_page)


def inspiration_jobs(en_list, cn_list, count=24, must=None, must_cn=None,
                     exclude=None, exclude_cn=None, cn=True, probe=True, sources=None, strict=True):
    """找灵感的各路搜索任务：[(路线名, search_images 参数)]，用 run_job 执行。
    sources：选用的站点 id（见 SOURCES）；不传用默认组合。cn=False 时跳过国内站。
    strict：只保留真正来自该站的结果（Bing 引导不是 100%，会混进别的站和购物页）。"""
    picked = [s for s in SOURCES if s["id"] in (set(sources) & SOURCE_IDS if sources else set(DEFAULT_SOURCES))]
    plan = []
    for s in picked:
        if s["lang"] == "cn" and not cn:
            continue
        lst = en_list if s["lang"] == "en" else cn_list
        for idx in range(min(s["phrases"], len(lst))):
            plan.append((s, lst[idx]))
    if not plan:
        return []
    # 每路取多少：总候选约 count 的 1.6 倍，平摊到各路（至少 10 张）
    per = max(10, int(count * 1.6 / len(plan)) + 1)
    jobs = []
    for s, phrase in plan:
        en = s["lang"] == "en"
        jobs.append((f"{s['name']}·{phrase}", dict(
            query=f"{phrase} {s['hint']}", count=per, must=must if en else must_cn,
            exclude=exclude if en else exclude_cn,
            market="en-US" if en else "zh-CN", tag=s["name"], probe=probe, relaxed=True,
            only=s["domains"] if strict else None)))
    return jobs


def _from_domains(r, domains):
    hosts = ""
    for u in (r.get("page"), r.get("url")):
        try:
            hosts += " " + (urllib.parse.urlparse(u or "").hostname or "").lower()
        except Exception:
            pass
    return any(d in hosts for d in domains)


def run_job(kw):
    """执行一路搜索，返回 (results, errors)"""
    kw = dict(kw)
    relaxed = kw.pop("relaxed", False)
    e = []
    try:
        out = (_search_relaxed if relaxed else search_images)(err=e, **kw)
    except Exception as ex:
        return [], [f"{type(ex).__name__}: {ex}"]
    return out, e


def _merge_jobs(jobs, count, per_page=2):
    from concurrent.futures import ThreadPoolExecutor

    def run(item):
        name, kw = item
        out, e = run_job(kw)
        return name, out, e

    buckets, errors = {}, []
    with ThreadPoolExecutor(max_workers=min(8, len(jobs) or 1)) as ex:
        for name, out, errs in ex.map(run, jobs):
            if errs and not out:
                errors.append(f"{name}: {errs[0]}")
            if out:
                buckets[name] = out

    merged, seen, pages = [], set(), {}
    order = [n for n, _ in jobs if n in buckets]
    i = 0
    while len(merged) < count:
        progressed = False
        for name in order:
            lst = buckets[name]
            if i >= len(lst):
                continue
            progressed = True
            r = lst[i]
            pg = r.get("page") or r["url"]
            if r["url"] in seen or pages.get(pg, 0) >= per_page:
                continue
            seen.add(r["url"])
            pages[pg] = pages.get(pg, 0) + 1
            merged.append(r)
            if len(merged) >= count:
                break
        if not progressed:
            break
        i += 1
    return merged, errors


def _search_relaxed(query, count=24, must=None, exclude=None, market="en-US", tag=None,
                    probe=True, err=None, only=None):
    """search_images 的宽松版：只做 must/exclude 和模板过滤，不要求标题命中查询词"""
    if not query or not query.strip():
        return []
    q = urllib.parse.quote(query.strip())
    results, seen = [], set()
    # 每路最多翻 2 页（多翻一页结果几乎不变，却要多等 3~5 秒）；
    # 只保留指定站点时多给一页，补上被筛掉的
    for page_no in range(3 if only else 2):
        if len(results) >= count:
            break
        try:
            html = _fetch_bing(q, market, page_no * 35, count * 3)
        except Exception as e:
            if err is not None:
                err.append(f"{type(e).__name__}: {e}")
            break
        if _parse_page(html, query, results, seen, count, must, exclude, tag, True) == 0:
            break
        if only:
            results[:] = [r for r in results if _from_domains(r, only)]
    if probe:
        probe_sizes(results)
    return results
