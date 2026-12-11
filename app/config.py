# -*- coding: utf-8 -*-
"""模型接口配置：存在数据目录的 config.json，界面「设置」里可改，免去设环境变量。

结构：
  {
    "vision": {"base_url": "...", "api_key": "...", "model": "..."},   识图模型（整理素材）
    "text":   {"base_url": "...", "api_key": "...", "model": "..."}    文本模型（拆解需求），可留空 → 复用识图模型
  }
环境变量仍然有效（优先级低于界面配置）：
  识图  VLM_API_KEY / VLM_BASE_URL / VLM_MODEL
  文本  LLM_API_KEY / LLM_BASE_URL / LLM_MODEL
"""

import json
import os
import threading

from paths import CONFIG_PATH

_LOCK = threading.Lock()

# 常用 OpenAI 兼容接口预设（界面下拉用）。model 是推荐的识图模型。
PRESETS = [
    {"name": "通义千问（阿里百炼）", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
     "model": "qwen-vl-max", "text_model": "qwen-plus"},
    {"name": "智谱 GLM", "base_url": "https://open.bigmodel.cn/api/paas/v4",
     "model": "glm-4v-plus", "text_model": "glm-4-flash"},
    {"name": "豆包（火山方舟）", "base_url": "https://ark.cn-beijing.volces.com/api/v3",
     "model": "", "text_model": "",
     "hint": "模型名填火山方舟控制台里的「模型 ID」（全小写、带版本号，如 doubao-seed-…），或 ep- 开头的推理接入点 ID；不能填显示名称"},
    {"name": "Moonshot Kimi", "base_url": "https://api.moonshot.cn/v1",
     "model": "moonshot-v1-8k-vision-preview", "text_model": "moonshot-v1-8k"},
    {"name": "OpenAI", "base_url": "https://api.openai.com/v1",
     "model": "gpt-4o-mini", "text_model": "gpt-4o-mini"},
    {"name": "DeepSeek（仅文本，不能识图）", "base_url": "https://api.deepseek.com/v1",
     "model": "", "text_model": "deepseek-chat"},
]


def _load():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _env(*names):
    for n in names:
        v = os.environ.get(n)
        if v:
            return v
    return ""


def vision():
    c = (_load().get("vision") or {})
    return {
        "base_url": (c.get("base_url") or _env("VLM_BASE_URL") or "").rstrip("/"),
        "api_key": c.get("api_key") or _env("VLM_API_KEY"),
        "model": c.get("model") or _env("VLM_MODEL"),
    }


IMAGE_DEFAULT_MODEL = "doubao-seedream-5-5-261028"   # 火山方舟 Seedream 5.5：图生图最多 10 张参考图


def image():
    """生图模型（创作工作台）。没单独配置时，识图用的是火山方舟就复用它的地址和密钥。"""
    c = (_load().get("image") or {})
    out = {"base_url": (c.get("base_url") or "").rstrip("/"), "api_key": c.get("api_key") or "",
           "model": c.get("model") or ""}
    if not out["api_key"]:
        v = vision()
        if v["api_key"] and "volces.com" in (v["base_url"] or ""):
            out["base_url"], out["api_key"] = v["base_url"], v["api_key"]
    if out["api_key"] and not out["base_url"]:
        out["base_url"] = "https://ark.cn-beijing.volces.com/api/v3"
    if out["api_key"] and not out["model"] and "volces.com" in out["base_url"]:
        out["model"] = IMAGE_DEFAULT_MODEL
    return out


def text():
    c = (_load().get("text") or {})
    out = {
        "base_url": (c.get("base_url") or _env("LLM_BASE_URL") or "").rstrip("/"),
        "api_key": c.get("api_key") or _env("LLM_API_KEY"),
        "model": c.get("model") or _env("LLM_MODEL"),
    }
    if not out["api_key"]:
        # 没单独配文本模型 → 复用识图模型（识图模型都能处理纯文本）
        v = vision()
        if v["api_key"] and v["base_url"]:
            out = {"base_url": v["base_url"], "api_key": v["api_key"], "model": v["model"]}
    if out["api_key"] and not out["base_url"]:
        out["base_url"] = "https://api.deepseek.com/v1"
        out["model"] = out["model"] or "deepseek-chat"
    return out


LIBRARY_DEFAULT = {"auto_ai": True, "watch": True, "roots": []}


def library():
    """素材库设置：auto_ai 新图入库时自动识图整理；watch 定时检查素材目录里的新图；roots 已添加的目录"""
    out = dict(LIBRARY_DEFAULT)
    out.update({k: v for k, v in (_load().get("library") or {}).items() if k in LIBRARY_DEFAULT})
    return out


def _write(raw):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(raw, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)
    try:
        os.chmod(CONFIG_PATH, 0o600)   # 密钥文件只给当前用户读
    except Exception:
        pass


def add_roots(roots):
    """记住添加过的素材目录（重启后继续监视）"""
    with _LOCK:
        raw = _load()
        lib = raw.get("library") or {}
        cur = list(lib.get("roots") or [])
        for r in roots:
            if r and r not in cur:
                cur.append(r)
        lib["roots"] = cur
        raw["library"] = lib
        _write(raw)
    return cur


def remove_root(root):
    with _LOCK:
        raw = _load()
        lib = raw.get("library") or {}
        lib["roots"] = [r for r in (lib.get("roots") or []) if r.rstrip(os.sep) != root.rstrip(os.sep)]
        raw["library"] = lib
        _write(raw)
    return lib["roots"]


def _mask(k):
    return (k[:4] + "…" + k[-4:]) if k and len(k) > 10 else ("已设置" if k else "")


def public():
    """给前端看的配置：密钥打码，永不回传明文"""
    raw = _load()
    out = {"presets": PRESETS}
    for sec in ("vision", "text", "image"):
        c = raw.get(sec) or {}
        out[sec] = {"base_url": c.get("base_url", ""), "model": c.get("model", ""),
                    "api_key_masked": _mask(c.get("api_key", "")),
                    "has_key": bool(c.get("api_key"))}
    v, t = vision(), text()
    out["vision_ready"] = bool(v["api_key"] and v["base_url"] and v["model"])
    out["text_ready"] = bool(t["api_key"])
    im = image()
    out["image_ready"] = bool(im["api_key"] and im["base_url"] and im["model"])
    out["image_effective"] = {"base_url": im["base_url"], "model": im["model"],
                              "shared": not (raw.get("image") or {}).get("api_key")}
    out["library"] = library()
    return out


def save(update):
    """合并保存。api_key 传空串表示「不修改」，传 null 表示清除。"""
    with _LOCK:
        raw = _load()
        for sec in ("vision", "text", "image"):
            if sec not in update:
                continue
            cur = raw.get(sec) or {}
            for k in ("base_url", "model"):
                if k in update[sec]:
                    cur[k] = (update[sec][k] or "").strip()
            if "api_key" in update[sec]:
                k = update[sec]["api_key"]
                if k is None:
                    cur.pop("api_key", None)
                elif k.strip():
                    cur["api_key"] = k.strip()
            raw[sec] = cur
        if isinstance(update.get("library"), dict):
            lib = raw.get("library") or {}
            for k in ("auto_ai", "watch"):
                if k in update["library"]:
                    lib[k] = bool(update["library"][k])
            raw["library"] = lib
        _write(raw)
    return public()
