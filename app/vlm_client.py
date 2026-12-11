# -*- coding: utf-8 -*-
"""识图大模型：给素材做分类、写描述、出检索词。

走 OpenAI 兼容的 /chat/completions（image_url 传 base64），
通义 qwen-vl / 智谱 glm-4v / 豆包 / Kimi vision / GPT-4o 都能用。配置见 config.py。

为什么要它：CLIP 只能在固定词表里「硬选」最像的风格，下载目录里的实拍照片、
详情页、截图根本不属于任何风格，也会被硬塞一个；检索词又直接用风格名拼，
结果就是什么图都搜成同一种风格。大模型能先判断「这是什么」，再用自己的话
描述并给出检索词，搜索质量取决于描述而不是标签。
"""

import base64
import io
import json
import re
import urllib.error
import urllib.request

import config

TAXONOMY = {
    "类型": ["实拍摄影", "产品图", "电商主图", "产品详情页", "海报", "Banner", "UI界面",
            "Logo/VI", "插画", "包装", "信息图表", "PPT/文档", "截图", "其他"],
    "设计语言": ["极简", "新中式", "国潮", "日系", "孟菲斯", "酸性设计", "3D渲染", "手绘涂鸦",
              "故障风", "大字报", "水彩", "像素风", "蒸汽波", "轻奢", "可爱插画风", "商务风",
              "科技感", "复古", "自然清新", "写实无明显风格"],
    "场景": ["电商促销", "品牌宣传", "节日热点", "社交媒体", "产品介绍", "活动邀请", "餐饮美食",
            "母婴儿童", "健康医疗", "教育文化", "美妆个护", "科技数码", "家居生活", "其他"],
}

SYSTEM_PROMPT = """你是资深视觉设计师，负责整理设计素材库。看图后只输出一个 JSON 对象，不要任何其他文字。

先判断「这是什么」，再判断风格。各类型的区分要点：
- 实拍摄影：真实场景/人物/物品的照片，非设计排版（有少量文字也算）
- 产品图：单个商品的棚拍或白底图，基本没有排版文字
- 电商主图：方形商品图 + 卖点文字/价格/角标
- 产品详情页：超长竖图，多段模块纵向堆叠（卖点、参数、场景图）
- 海报 / Banner：以排版和标题为主的宣传画面；Banner 为宽横幅
- 截图：软件、网页、聊天记录等屏幕截图；UI界面 指设计稿
不确定时置信度给低，不要硬套风格：没有明显设计风格的照片选「写实无明显风格」。

输出格式：
{
  "类型": [["标签", 置信度0-100], ...],     // 1-3 个，从可选项里选
  "设计语言": [["标签", 置信度], ...],       // 1-3 个
  "场景": [["标签", 置信度], ...],           // 1-3 个
  "描述": "一句话描述画面：主体、构图、配色、质感，不超过50字",
  "主体_cn": "画面主体的通用品类，2-6字，不带品牌名，如 香水瓶 / 瓶装牛奶 / 护发精油 / 运动鞋；纯图形、UI、抽象画面填空字符串",
  "主体_en": "同上的英文，1-3词，如 perfume bottle / milk bottle / hair oil",
  "关键词_cn": ["3-5 个中文检索短语，用于在站酷/花瓣等找同类参考，每条2-6字"],
  "关键词_en": ["3-5 个英文检索短语，用于 Pinterest/Behance 找同类参考，每条2-5词"],
  "设计参考价值": 0-100,  // 作为设计参考的价值；表情包、随手拍、证件、纯文字截图给低分
  "灵感词_cn": ["2-3 条中文「风格」检索短语，每条 3-5 个词，用空格分隔"],
  "灵感词_en": ["2-3 条英文「风格」检索短语，每条 3-6 个词"]
}
关键词要描述「这张图本身」（主体+形式+风格+配色），不要泛泛的「设计」「素材」。

灵感词用来找「风格相近、但内容不同」的优秀品牌作品，给设计师找灵感，规则很严格：
- 只描述视觉做法：表现形式（静物摄影/人物大片/手持产品特写/插画/3D渲染/大字排版/拼贴…）、色调与光线（清透蓝调、暖调自然光、高饱和红金…）、构图与氛围（大留白、低机位仰拍、节日喜庆、田园治愈…）
- 不要出现具体品类和商品（牛奶、鸡蛋、冰淇淋、手机…）、品牌名、图中的文案
- 不要出现「海报、模板、素材、设计、背景」这类词，它们只会搜到模板站
- 可以带「品牌」「广告大片」「campaign」「branding」这类指向品牌作品的词
例：一张蓝天下手持牛奶瓶的海报 → 灵感词_cn ["清透蓝调 手持特写 品牌摄影", "蓝天 极简 产品广告大片"]，灵感词_en ["minimal blue sky product photography", "clean airy brand campaign"]

可选标签：
类型：""" + " / ".join(TAXONOMY["类型"]) + """
设计语言：""" + " / ".join(TAXONOMY["设计语言"]) + """
场景：""" + " / ".join(TAXONOMY["场景"])


def configured():
    v = config.vision()
    return bool(v["api_key"] and v["base_url"] and v["model"])


def _img_b64(pil_img, max_side=1024):
    """超长图（详情页）按宽度缩放、保留更多纵向像素，否则模型看不清模块结构"""
    im = pil_img.convert("RGB")
    w, h = im.size
    if h > w * 2.5:
        s = min(1.0, 640 / w)
        im = im.resize((max(1, int(w * s)), max(1, int(h * s))))
        if im.height > 2400:
            im = im.crop((0, 0, im.width, 2400))
    else:
        im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return base64.b64encode(buf.getvalue()).decode()


def _post(payload, timeout):
    v = config.vision()
    if not (v["api_key"] and v["base_url"]):
        raise RuntimeError("还没配置识图模型：请在「设置」里填写接口地址、模型和 API 密钥")
    url, token = v["base_url"] + "/chat/completions", v["api_key"]
    payload["model"] = v["model"]
    if "volces.com" in url:   # 火山方舟（豆包）默认开深度思考：每张图慢 10 倍以上、贵约 6 倍，分类用不上
        payload.setdefault("thinking", {"type": "disabled"})
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        # 把服务商返回的错误说明带出来（密钥错、模型名错、余额不足等），否则只看到「HTTP 401」
        raw = e.read().decode("utf-8", "ignore")
        detail = raw[:300]
        try:   # OpenAI 兼容接口的错误体：{"error": {"code": ..., "message": ...}}，只取人话部分
            err = json.loads(raw).get("error") or {}
            detail = (err.get("message") or detail)[:300]
        except Exception:
            pass
        hint = ""
        if e.code == 404:
            hint = "（模型名或接口地址不对：豆包要填控制台里的小写模型 ID 或 ep- 开头的接入点 ID，不是显示名称）"
        elif e.code in (401, 403):
            hint = "（API 密钥无效或没有该模型的权限）"
        raise RuntimeError(f"HTTP {e.code} {detail}{hint}") from None
    return data["choices"][0]["message"]["content"]


def analyze(pil_img, filename="", size=None, timeout=60):
    """识图分析一张图。成功返回 dict（含 类型/设计语言/场景/描述/关键词_cn/关键词_en/设计参考价值），
    失败抛异常（调用方决定是否回退 CLIP，并把错误展示给用户）。"""
    w, h = size or pil_img.size
    hint = f"原图尺寸 {w}×{h}"
    if h > w * 2.5:
        hint += "（超长竖图）"
    if filename:
        hint += f"；文件名：{filename[:60]}（仅供参考，可能无关）"
    payload = {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + _img_b64(pil_img)}},
                {"type": "text", "text": hint + "。按要求输出 JSON。"},
            ]},
        ],
        "max_tokens": 700,
        "temperature": 0.1,
    }
    out = parse(_post(payload, timeout))
    if not out:
        raise ValueError("模型输出无法解析为分类 JSON")
    return out


PROMPT_SYSTEM = """你是 AI 绘画提示词专家，帮设计师把一张参考图转成能生成「同风格画面」的提示词。
看图后只输出一个 JSON 对象，不要任何其他文字：
{
  "主体": "一句话说清画面是什么",
  "中文提示词": "给即梦 / 可灵 / 通义万相用，100~180 字，按「主体与场景 → 构图与视角 → 设计风格 → 配色（写颜色名）→ 光影与质感 → 版式与字体（有文字时）→ 画质」的顺序写成通顺的一段话",
  "英文提示词": "给 Midjourney / Stable Diffusion / Flux 用，45~90 个英文词，逗号分隔的短语，同样的顺序，最后加画质词",
  "负面提示词": "英文，逗号分隔，列出会破坏这个风格的元素（如 blurry, low quality, watermark 及与风格冲突的东西）",
  "画面文字": "图中主要文字原样抄下（标题、卖点），没有则空字符串",
  "风格要点": ["3~5 个最关键的风格特征，中文短语"]
}
要求：
- 目标是复刻视觉风格，不是复刻具体内容：品牌名、Logo、人物身份不要写进提示词，用通用描述代替（如 a milk bottle, a young woman）。
- 有文字的海报/详情页：写清文字区域的位置、字体气质（粗黑体、书法、衬线等）和层级，提示词里用 "headline text area" / "标题文字区" 表示，不要把具体文案写进去。
- 配色写具体颜色名（如 墨绿、奶油白、cobalt blue），不要只说「好看的配色」。
- 实拍照片要写镜头与光线（如 85mm, soft window light, shallow depth of field）；插画/3D 要写媒介和渲染方式。"""


def gen_prompt(pil_img, size=None, timeout=60):
    """把一张图转成生图提示词。返回 dict：主体 / 中文提示词 / 英文提示词 / 负面提示词 / 画面文字 / 风格要点"""
    w, h = size or pil_img.size
    payload = {
        "messages": [
            {"role": "system", "content": PROMPT_SYSTEM},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + _img_b64(pil_img)}},
                {"type": "text", "text": f"原图尺寸 {w}×{h}。按要求输出 JSON。"},
            ]},
        ],
        "max_tokens": 900,
        "temperature": 0.3,
    }
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", (_post(payload, timeout) or "").strip(), flags=re.S).strip()
    try:
        obj = json.loads(txt)
    except Exception:
        m = re.search(r"\{.*\}", txt, re.S)
        if not m:
            raise ValueError("模型输出无法解析为提示词 JSON")
        obj = json.loads(m.group(0))
    out = {k: (obj.get(k) or "").strip() if isinstance(obj.get(k), str) else obj.get(k)
           for k in ("主体", "中文提示词", "英文提示词", "负面提示词", "画面文字")}
    pts = obj.get("风格要点") or []
    out["风格要点"] = [str(x).strip() for x in pts if str(x).strip()][:5] if isinstance(pts, list) else []
    if not out.get("中文提示词") and not out.get("英文提示词"):
        raise ValueError("模型没有给出提示词")
    return out


OPTIMIZE_SYSTEM = """你是资深的 AI 生图提示词工程师，熟悉豆包 Seedream、Midjourney 的写法。
用户给你一段生图提示词（可能很短、很口语），可能附带参考图。把它改写成更容易出好图的提示词：
- 保留用户原意和所有明确要求（主体、文字内容、品牌元素、比例倾向），不要擅自换主题
- 补全画面要素：主体细节、场景与道具、构图与机位、光线、色调配色、材质质感、风格与画质词
- 有参考图时，按「参考方式」说明怎么用参考图（借鉴风格 / 保留主体 / 局部修改），提示词里用「图1」「图2」指代
- 需要画面出现文字时，把文字原样放在中文引号里并说明位置
- 中文，一段话，80~220 字；不要分点、不要解释、不要加负面提示词
只输出 JSON：{"提示词": "...", "改动": ["一句话说明改了什么，2-4 条"]}"""

_MODE_TXT = {"style": "借鉴风格（学参考图的配色构图质感，内容按提示词画）", "subject": "保留主体（参考图里的产品/人物不变，换场景风格）",
             "edit": "局部修改（在参考图1上按描述改，其他保持不变）", "free": "自由发挥（参考图只作灵感）"}


def optimize_prompt(prompt, mode="free", ref_imgs=None, timeout=60):
    """一键优化生图提示词。ref_imgs：PIL 图列表（最多 3 张给模型看）。返回 {"提示词", "改动"}"""
    content = []
    for im in (ref_imgs or [])[:3]:
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + _img_b64(im, 768)}})
    note = f"参考图 {len(ref_imgs)} 张，参考方式：{_MODE_TXT.get(mode, _MODE_TXT['free'])}。" if ref_imgs else "没有参考图。"
    content.append({"type": "text", "text": f"{note}\n原提示词：{prompt.strip()}\n按要求输出 JSON。"})
    payload = {"messages": [{"role": "system", "content": OPTIMIZE_SYSTEM}, {"role": "user", "content": content}],
               "max_tokens": 700, "temperature": 0.5}
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", (_post(payload, timeout) or "").strip(), flags=re.S).strip()
    try:
        obj = json.loads(txt)
    except Exception:
        m = re.search(r"\{.*\}", txt, re.S)
        obj = json.loads(m.group(0)) if m else {"提示词": txt}
    out = (obj.get("提示词") or "").strip()
    if not out:
        raise ValueError("模型没有给出优化后的提示词")
    ch = obj.get("改动") or []
    return {"提示词": out, "改动": [str(x).strip() for x in ch if str(x).strip()][:4] if isinstance(ch, list) else []}


def classify_image(path, timeout=60):
    """兼容旧接口：按路径分类，失败返回 None"""
    try:
        from PIL import Image
        im = Image.open(path)
        im.load()
        return dims_of(analyze(im, timeout=timeout))
    except Exception:
        return None


def test_connection():
    """设置页「测试连接」：拿一张纯色小图走一遍完整流程"""
    from PIL import Image
    im = Image.new("RGB", (256, 256), "#c8102e")
    return analyze(im, timeout=40)


def dims_of(ai):
    """从分析结果里取三个分类维度（与 CLIP 分类结果同格式）"""
    if not ai:
        return None
    d = {k: ai[k] for k in TAXONOMY if ai.get(k)}
    return d or None


def parse(content):
    txt = (content or "").strip()
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.S).strip()
    try:
        obj = json.loads(txt)
    except Exception:
        m = re.search(r"\{.*\}", txt, re.S)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
        except Exception:
            return None
    if not isinstance(obj, dict):
        return None
    out = {}
    for dim, labels in TAXONOMY.items():
        clean = []
        for row in obj.get(dim) or []:
            if isinstance(row, (list, tuple)) and len(row) >= 2:
                label, sc = str(row[0]).strip(), row[1]
            elif isinstance(row, dict):
                label, sc = str(row.get("标签") or row.get("label") or "").strip(), row.get("置信度", 60)
            elif isinstance(row, str):
                label, sc = row.strip(), 60
            else:
                continue
            if label not in labels:
                continue
            try:
                sc = max(0, min(100, int(float(sc))))
            except Exception:
                sc = 50
            if label not in [c[0] for c in clean]:
                clean.append([label, sc])
        if clean:
            out[dim] = sorted(clean, key=lambda x: -x[1])[:3]
    if not out:
        return None

    def words(key, n=5):
        arr = obj.get(key) or []
        if isinstance(arr, str):
            arr = re.split(r"[,，、;；]", arr)
        res = []
        for x in arr:
            x = re.sub(r"[\"'“”‘’。.!！?？]", "", str(x)).strip()
            if x and x not in res and len(x) <= 40:
                res.append(x)
        return res[:n]

    out["描述"] = str(obj.get("描述") or "").strip()[:120]
    for k, n in (("主体_cn", 12), ("主体_en", 40)):
        v = re.sub(r"[\"'“”‘’。.!！?？/]", " ", str(obj.get(k) or "")).strip()
        out[k] = v if len(v) <= n else ""
    out["关键词_cn"] = words("关键词_cn")
    out["关键词_en"] = words("关键词_en")
    out["灵感词_cn"] = words("灵感词_cn", 3)
    out["灵感词_en"] = words("灵感词_en", 3)
    try:
        out["设计参考价值"] = max(0, min(100, int(float(obj.get("设计参考价值", 60)))))
    except Exception:
        out["设计参考价值"] = 60
    return out
