# -*- coding: utf-8 -*-
"""生图接口（创作工作台）：火山方舟 Seedream 的 /images/generations，也兼容 OpenAI 风格的同名接口。

参考图以 data URI（data:image/jpeg;base64,...）放在 image 字段：单张给字符串，多张给数组。
Seedream 5.5 不支持「组图」，要几张就并发请求几次，每次出 1 张。
"""

import base64
import io
import json
import math
import urllib.error
import urllib.request

import config

# 参考方式 → 写在提示词前面的说明（模型按自然语言理解参考图怎么用）
MODES = {
    "style": "参考图只作为风格参考：沿用参考图的配色、构图方式、光影、材质质感和设计风格，"
             "画面内容按下面的描述重新创作，不要照搬参考图里的具体物体和文字。",
    "subject": "保持参考图中主体（产品 / 人物）的外观、形状和细节不变，按下面的描述重新设计场景、背景、构图和风格。",
    "edit": "以参考图为底图，只按下面的要求修改，其余部分尽量保持不变。",
    "free": "",
}

# 清晰度档位 → 目标总像素（Seedream 5.5 宽高范围约 1280x720 ~ 2880x2880）
QUALITY = {"1K": 1024 * 1024, "1.5K": 1536 * 1536, "2K": 2048 * 2048}


def configured():
    c = config.image()
    return bool(c["api_key"] and c["base_url"] and c["model"])


def size_for(ratio, quality="2K"):
    """按比例算宽高（总像素≈档位，宽高取 16 的倍数，并夹在接口允许的范围里）"""
    try:
        a, b = [float(x) for x in str(ratio).split(":")]
        r = a / b
    except Exception:
        r = 1.0
    r = min(max(r, 1 / 3), 3)
    total = QUALITY.get(quality, QUALITY["2K"])
    total = max(total, 1280 * 720)
    w = math.sqrt(total * r)
    h = w / r
    s = min(1.0, 2880 / max(w, h))
    w, h = int(w * s) // 16 * 16, int(h * s) // 16 * 16
    return f"{w}x{h}"


def _data_uri(pil_img, max_side=2048):
    im = pil_img.convert("RGB")
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def build_prompt(prompt, mode, n_refs):
    prompt = (prompt or "").strip()
    if not n_refs:
        return prompt
    head = MODES.get(mode, MODES["style"])
    if n_refs > 1 and head:
        head = f"共 {n_refs} 张参考图（按顺序为图1、图2…）。" + head
    return (head + "\n" + prompt).strip()


def _post(payload, timeout=180):
    c = config.image()
    req = urllib.request.Request(
        c["base_url"] + "/images/generations", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {c['api_key']}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "ignore")
        detail = raw[:300]
        try:
            err = json.loads(raw).get("error") or {}
            detail = (err.get("message") or detail)[:300]
        except Exception:
            pass
        hint = ""
        if e.code == 404:
            hint = "（生图模型 ID 不对，或还没在火山方舟控制台开通这个模型）"
        elif e.code in (401, 403):
            hint = "（API 密钥无效，或账号没有开通生图模型）"
        elif e.code == 429:
            hint = "（请求太频繁或额度用完，稍后再试）"
        raise RuntimeError(f"HTTP {e.code} {detail}{hint}") from None


def _fetch(url, timeout=120):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DesignFanxi"}),
                                timeout=timeout) as r:
        return r.read()


def generate_one(prompt, refs=None, size="2048x2048", watermark=False):
    """生成 1 张，返回图片字节。refs：PIL 图片列表（参考图）。"""
    c = config.image()
    payload = {"model": c["model"], "prompt": prompt, "size": size,
               "response_format": "url", "watermark": bool(watermark)}
    if refs:
        uris = [_data_uri(im) for im in refs[:10]]
        payload["image"] = uris[0] if len(uris) == 1 else uris
    if "volces.com" in c["base_url"] and "seedream-4" not in c["model"]:
        payload["output_format"] = "png"   # Seedream 4.0 只出 jpeg
    data = _post(payload)
    if data.get("error"):
        e = data["error"]
        raise RuntimeError(f"{e.get('code', '')} {e.get('message', '')}".strip())
    items = data.get("data") or []
    if not items:
        raise RuntimeError("接口没有返回图片")
    it = items[0]
    if it.get("b64_json"):
        return base64.b64decode(it["b64_json"])
    if it.get("url"):
        return _fetch(it["url"])
    raise RuntimeError(f"接口返回里没有图片：{str(it)[:160]}")
