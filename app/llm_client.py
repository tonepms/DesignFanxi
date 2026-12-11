# -*- coding: utf-8 -*-
"""把用户的一句话需求拆解成可检索的结构化条件。

两条路：
  1. LLM（推荐）：配置 OPENAI 兼容接口即可，支持 DeepSeek / 通义 / Moonshot / 智谱。
     环境变量：LLM_API_KEY、LLM_BASE_URL、LLM_MODEL
  2. 本地规则（兜底）：没配 key 时自动启用，靠词表匹配。
     不如 LLM 聪明，但不会失效，也不会让功能「没配 key 就不能用」。

统一输出结构：
  {
    "engine": "llm" | "rules",
    "风格": [...], "类型": [...], "场景": [...], "颜色": [...],
    "排除": [...],
    "en": [英文检索词...],
    "cn": [中文检索词...],
    "note": "给用户看的拆解说明"
  }
"""

import json
import os
import re
import urllib.request

import config

# 配置在每次调用时读取（界面「设置」里改完即时生效，不用重启）

SYSTEM_PROMPT = """你是设计检索助手。用户会给你一句话的设计需求，你要把它拆解成检索条件，只输出 JSON，不要任何其他文字。

输出格式：
{
  "风格": ["风格词，2-4字，如 轻奢/国潮/极简"],
  "类型": ["载体类型，如 海报/包装/详情页/Logo/UI界面/插画"],
  "场景": ["使用场景，如 节日热点/电商促销/品牌宣传"],
  "颜色": ["颜色特征，如 红金/蓝紫/低饱和/黑白"],
  "排除": ["用户明确不要的元素，如 卡通"],
  "en": ["2-3 个英文检索词，用于搜国际设计站，每条是完整短语"],
  "cn": ["2-3 个中文检索词，用于搜国内设计站，每条是完整短语"],
  "note": "一句话说明你怎么理解的，不超过 40 字"
}

规则：
- 用户没说的维度就留空数组，不要编造。
- 否定表达（不要/避免/别太/不要太）必须进「排除」，不要进风格。
- en/cn 要短，3-5 个词，不要带标点。
- 只输出 JSON。"""


# ---------------------------------------------------------------- 本地规则兜底

# 颜色词 → (英文, 中文补充)
_COLORS = {
    "红金": ("red gold", "红金"), "红": ("red", "红色"), "金": ("gold", "金色"),
    "蓝": ("blue", "蓝色"), "蓝紫": ("blue purple", "蓝紫"), "紫": ("purple", "紫色"),
    "绿": ("green", "绿色"), "粉": ("pink", "粉色"), "黑白": ("black white", "黑白"),
    "莫兰迪": ("morandi muted", "莫兰迪"), "马卡龙": ("macaron pastel", "马卡龙"),
    "低饱和": ("desaturated muted", "低饱和"), "高饱和": ("vivid saturated", "高饱和"),
    "霓虹": ("neon", "霓虹"), "渐变": ("gradient", "渐变"), "撞色": ("color blocking", "撞色"),
    "大地色": ("earth tone", "大地色"), "青": ("cyan teal", "青色"),
}

# 风格词 → (英文, 中文)
_STYLES = {
    "高级感": ("premium luxury", "高级感"), "轻奢": ("luxury premium", "轻奢"),
    "极简": ("minimalist", "极简"), "简约": ("minimal clean", "简约"),
    "国潮": ("guochao chinese style", "国潮"), "新中式": ("new chinese style", "新中式"),
    "复古": ("retro vintage", "复古"), "赛博": ("cyberpunk", "赛博"),
    "蒸汽波": ("vaporwave", "蒸汽波"), "孟菲斯": ("memphis", "孟菲斯"),
    "可爱": ("cute kawaii", "可爱"), "卡通": ("cartoon", "卡通"),
    "商务": ("corporate business", "商务"), "科技": ("tech futuristic", "科技"),
    "手绘": ("hand drawn", "手绘"), "水彩": ("watercolor", "水彩"),
    "日系": ("japanese style", "日系"), "ins风": ("instagram aesthetic", "ins风"),
    "杂志": ("editorial magazine", "杂志风"), "故障": ("glitch", "故障风"),
}

# 类型词 → (英文, 中文)
_TYPES = {
    "包装": ("packaging design", "包装"), "礼盒": ("gift box packaging", "礼盒"),
    "海报": ("poster design", "海报"), "详情页": ("product detail page", "详情页"),
    "主图": ("ecommerce main image", "主图"), "banner": ("banner design", "banner"),
    "logo": ("logo design", "logo"), "标志": ("logo design", "标志"),
    "ui": ("ui design", "UI界面"), "界面": ("ui design", "界面"),
    "插画": ("illustration", "插画"), "摄影": ("photography", "摄影"),
    "折页": ("brochure leaflet", "折页"), "画册": ("brochure catalog", "画册"),
    "名片": ("business card", "名片"), "菜单": ("menu design", "菜单"),
    "展架": ("roll up banner", "展架"), "kv": ("key visual", "KV"),
}

# 场景词 → (英文, 中文)
_SCENES = {
    "中秋": ("mid autumn festival", "中秋"), "春节": ("chinese new year", "春节"),
    "端午": ("dragon boat festival", "端午"), "国庆": ("national day", "国庆"),
    "圣诞": ("christmas", "圣诞"), "双11": ("double 11 sale", "双11"),
    "双十一": ("double 11 sale", "双十一"), "618": ("618 sale", "618"),
    "促销": ("promotion sale", "促销"), "电商": ("ecommerce", "电商"),
    "新品": ("new product launch", "新品"), "开业": ("grand opening", "开业"),
    "周年": ("anniversary", "周年庆"), "活动": ("event campaign", "活动"),
    "品牌": ("brand identity", "品牌"), "招聘": ("recruitment", "招聘"),
    "母婴": ("baby kids", "母婴"), "美妆": ("beauty cosmetics", "美妆"),
    "食品": ("food", "食品"), "餐饮": ("restaurant food", "餐饮"),
    "茶": ("tea", "茶"), "咖啡": ("coffee", "咖啡"),
}

# 长的否定词放前面：否则「不要太花哨」会先命中「不要」，把「太花哨」当成排除词
_NEG_PAT = re.compile(r"(不要太|不想要|别太|不要|别要|避免|不能|去掉|拒绝|别用|不用)\s*([^\s，,。.、；;]{1,8})")


def _rules_decompose(brief):
    """本地规则拆解：词表匹配 + 否定表达识别。"""
    text = (brief or "").strip()
    low = text.lower()

    excludes = []
    # 先摘出否定片段，避免「不要卡通」被当成风格词
    for m in _NEG_PAT.finditer(text):
        w = m.group(2).strip()
        if w:
            excludes.append(w)
    # 把否定片段从正文中剔除，再做正向匹配
    positive = _NEG_PAT.sub(" ", text)

    def pick(table):
        """长词优先，命中后把片段从文本里消耗掉。

        否则「红金」会被重复拆成 红金/红色/金色 三个词 —— 短词和长词同时命中，
        检索词里就会堆满近义词，反而稀释权重。
        """
        hits = []
        work = positive.lower()
        for k in sorted(table, key=len, reverse=True):
            if k in work:
                hits.append((k, table[k][0], table[k][1]))
                work = work.replace(k, " ")
        return hits

    styles = pick(_STYLES)
    types = pick(_TYPES)
    scenes = pick(_SCENES)
    colors = pick(_COLORS)

    # 排除词若同时命中正向词表，从正向结果里去掉（如「不要卡通」）
    styles = [s for s in styles if s[0] not in excludes]

    en_parts = [t[1] for t in types[:2]] + [s[1] for s in styles[:2]] + \
               [sc[1] for sc in scenes[:1]] + [c[1] for c in colors[:2]]
    cn_parts = [t[2] for t in types[:2]] + [s[2] for s in styles[:2]] + \
               [sc[2] for sc in scenes[:1]] + [c[2] for c in colors[:2]]

    en = [" ".join(en_parts)] if en_parts else []
    cn = [" ".join(cn_parts)] if cn_parts else []
    # 词太长时拆成两条，提高召回
    if len(en_parts) > 3:
        en.append(" ".join(en_parts[:2] + en_parts[-1:]))
    if len(cn_parts) > 3:
        cn.append(" ".join(cn_parts[:2] + cn_parts[-1:]))

    note = "按词表识别：" + "、".join(
        x for x in [types and "类型", styles and "风格", scenes and "场景", colors and "颜色"]
        if x) if (types or styles or scenes or colors) else "未识别到设计要素，请补充具体风格或类型"

    return {
        "engine": "rules",
        "风格": [s[2] for s in styles],
        "类型": [t[2] for t in types],
        "场景": [sc[2] for sc in scenes],
        "颜色": [c[2] for c in colors],
        "排除": excludes,
        "en": en,
        "cn": cn,
        "note": note,
    }


# ---------------------------------------------------------------- LLM 调用

def _llm_decompose(brief, timeout=40):
    c = config.text()
    payload = {
        "model": c["model"],
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": brief},
        ],
        "temperature": 0.3,
        "max_tokens": 600,
    }
    if "volces.com" in c["base_url"]:   # 豆包关闭深度思考（文本模型回退到识图配置时也会走到这里）
        payload["thinking"] = {"type": "disabled"}
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        c["base_url"] + "/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + c["api_key"]})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    content = data["choices"][0]["message"]["content"].strip()
    # 模型偶尔会包 ```json ```，剥掉
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S).strip()
    obj = json.loads(content)
    for k in ("风格", "类型", "场景", "颜色", "排除", "en", "cn"):
        if not isinstance(obj.get(k), list):
            obj[k] = []
    obj["engine"] = "llm"
    obj.setdefault("note", "")
    return obj


def available():
    """是否配置了 LLM"""
    return bool(config.text()["api_key"])


_ALL_TABLES = (_STYLES, _TYPES, _SCENES, _COLORS)


def to_en(word):
    """把中文设计词映射成英文检索词；查不到返回空串。

    用于「排除」这类需要中英双路过滤的场景。
    """
    w = (word or "").strip().lower()
    for tb in _ALL_TABLES:
        if w in tb:
            return tb[w][0].split()[0]
    return ""


def decompose(brief):
    """拆解用户需求。LLM 优先，失败或未配置则退回本地规则。

    返回值一定结构完整，调用方不用判空。
    """
    brief = (brief or "").strip()
    if not brief:
        return {"engine": "none", "风格": [], "类型": [], "场景": [], "颜色": [],
                "排除": [], "en": [], "cn": [], "note": ""}
    if available():
        try:
            return _llm_decompose(brief)
        except Exception as e:
            out = _rules_decompose(brief)
            out["note"] = f"AI 拆解失败（{type(e).__name__}），已用本地规则：{out['note']}"
            out["engine"] = "rules"
            out["llm_error"] = f"{type(e).__name__}: {e}"
            return out
    out = _rules_decompose(brief)
    out["note"] = "未配置 AI 接口，用本地规则拆解。" + out["note"]
    return out
