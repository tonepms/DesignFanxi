# -*- coding: utf-8 -*-
"""素材解析引擎：色板 / 构图 / 渐变检测 / CLIP 向量与零样本分类"""

import math
import os
from collections import Counter

from PIL import Image

from vocab import VOCAB, build_queries


def _hx(c):
    return "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, v)) for v in c))


def _rgb_to_hls(r, g, b):
    r, g, b = r / 255.0, g / 255.0, b / 255.0
    mx, mn = max(r, g, b), min(r, g, b)
    l = (mx + mn) / 2
    if mx == mn:
        return 0.0, l, 0.0
    d = mx - mn
    s = d / (2 - mx - mn) if l > 0.5 else d / (mx + mn)
    if mx == r:
        h = ((g - b) / d + (6 if g < b else 0)) / 6
    elif mx == g:
        h = ((b - r) / d + 2) / 6
    else:
        h = ((r - g) / d + 4) / 6
    return h * 360, l, s


def extract_colors(img, max_colors=6):
    """主色提取：分区量化 + 白色合并 + HSL 排序"""
    small = img.convert("RGB")
    small.thumbnail((200, 200))
    q = small.quantize(colors=24, method=Image.MEDIANCUT)
    pal = q.getpalette()
    counts = Counter(q.getdata())
    total = sum(counts.values())

    items = []
    for idx, cnt in counts.most_common(24):
        rgb = tuple(pal[idx * 3: idx * 3 + 3])
        h, l, s = _rgb_to_hls(*rgb)
        pct = cnt / total
        # 近白/近黑作为"背景候选"处理，只在占比大时保留
        if (l > 0.92 and s < 0.15) or l < 0.08:
            if pct < 0.35:
                continue
        items.append((rgb, pct, h, l, s))

    items.sort(key=lambda t: -t[1])
    top = items[:max_colors]
    return [
        {"hex": _hx(rgb), "pct": round(pct * 100, 1), "h": int(h), "l": round(l, 2), "s": round(s, 2)}
        for rgb, pct, h, l, s in top
    ]


def color_metrics(colors):
    """色彩语言：饱和度档位 / 明度档位 / 色相对比"""
    if not colors:
        return {"saturation": "未知", "brightness": "未知", "contrast": "未知", "warm_cold": "未知"}
    ws = sum(c["pct"] for c in colors) or 1
    avg_s = sum(c["s"] * c["pct"] for c in colors) / ws
    avg_l = sum(c["l"] * c["pct"] for c in colors) / ws
    ls = [c["l"] for c in colors]
    l_range = max(ls) - min(ls)

    sat = "低饱和" if avg_s < 0.30 else ("中饱和" if avg_s < 0.55 else "高饱和")
    bri = "低明度" if avg_l < 0.35 else ("中明度" if avg_l < 0.65 else "高明度")
    con = "弱对比" if l_range < 0.35 else ("中对比" if l_range < 0.6 else "强对比")

    warm = 0.0
    cold = 0.0
    for c in colors:
        if c["s"] < 0.15 or (0.35 < c["l"] < 0.65 and c["s"] < 0.2):
            continue
        if c["h"] < 55 or c["h"] > 330:
            warm += c["pct"]
        elif 160 < c["h"] < 270:
            cold += c["pct"]
    wc = "冷暖平衡" if abs(warm - cold) < ws * 0.15 else ("暖色调" if warm > cold else "冷色调")

    return {"saturation": sat, "brightness": bri, "contrast": con, "warm_cold": wc}


def detect_gradient(img, sample_points=7):
    """背景渐变检测：左右边缘采样，判断竖向渐变一致性"""
    rgb = img.convert("RGB")
    w, h = rgb.size
    tops, bottoms, mismatches = [], [], 0
    for i in range(sample_points):
        y = int(h * (0.08 + 0.84 * i / (sample_points - 1)))
        l = rgb.getpixel((4, y))
        r = rgb.getpixel((w - 5, y))
        tops.append(l)
        bottoms.append(r)
        if sum(abs(a - b) for a, b in zip(l, r)) > 150:
            mismatches += 1
    delta = [sum(abs(a - b) for a, b in zip(t, b)) / 3 for t, b in zip(tops, bottoms)]
    top_l = sum(t for t in delta) / len(delta)
    has_gradient = top_l > 40 and mismatches <= 1
    return {
        "vertical_gradient": bool(has_gradient),
        "strength": round(top_l, 1),
        "from": _hx(tops[0]),
        "to": _hx(tops[-1]),
    }


def composition_metrics(img):
    """构图：三分格主色、视觉重量分布、主体占比估计"""
    rgb = img.convert("RGB")
    w, h = rgb.size
    aspect = round(w / h, 2)
    grid = []
    for r in range(3):
        row = []
        for c in range(3):
            cell = rgb.crop((c * w // 3, r * h // 3, (c + 1) * w // 3, (r + 1) * h // 3))
            cq = cell.quantize(colors=2, method=Image.MEDIANCUT)
            cp = cq.getpalette()
            cc = Counter(cq.getdata())
            idx, _ = cc.most_common(1)[0]
            row.append(_hx(tuple(cp[idx * 3: idx * 3 + 3])))
        grid.append(row)

    gray = img.convert("L")
    gw, gh = 40, 40
    small = gray.resize((gw, gh))
    px = list(small.getdata())
    means = [sum(px[i * gw:(i + 1) * gw]) / gw for i in range(gh)]
    row_hots = [m for m in means]
    top_w = sum(1 for m in row_hots[:12] if m > 140)
    bot_w = sum(1 for m in row_hots[-12:] if m > 140)
    left_w = sum(1 for i in range(gh) for x in px[i * gw:i * gw + 10] if x > 140)
    right_w = sum(1 for i in range(gh) for x in px[i * gw + 30:i * gw + 40] if x > 140)

    return {
        "aspect": aspect,
        "grid3x3": grid,
        "bright_top": top_w > 6, "bright_bottom": bot_w > 6,
        "bright_left": left_w > 90, "bright_right": right_w > 90,
        "width": w, "height": h,
    }


def analyze_image(img):
    colors = extract_colors(img)
    return {
        "colors": colors,
        "color_language": color_metrics(colors),
        "gradient": detect_gradient(img),
        "composition": composition_metrics(img),
    }


class ClipAnalyzer:
    """CLIP 语义引擎。

    后端优先级：
      1. ONNX（data/clip-onnx，桌面版唯一后端）—— 只要 onnxruntime，不要 torch
      2. torch + open_clip（开发模式兜底；也用于改了词表、ONNX 文本向量缺失时）
    两个都不可用时 available=False，上层自动降级为只做色板/构图。
    """

    def __init__(self, model_name="ViT-B-32", pretrained="openai"):
        import paths
        self.available = False
        self.backend = "none"
        self._onnx = None
        self._torch_model = None
        self._text_cache = {}   # dim -> [N,512] 归一化文本向量；词表固定，算一次即可

        if os.path.isfile(os.path.join(paths.ONNX_DIR, "image_encoder.onnx")):
            try:
                from clip_onnx import OnnxClip
                self._onnx = OnnxClip(paths.ONNX_DIR)
                self.available, self.backend = True, "onnx"
            except Exception as e:
                print("ONNX 后端加载失败：", e)

        # 开发模式：没有 ONNX，或 ONNX 缺新 prompt 的文本向量时，用 torch
        missing = self._onnx is not None and any(
            self._onnx.text_features([p for _, ps in entries for p in ps]) is None
            for entries in VOCAB.values())
        if self._onnx is None or missing:
            try:
                import torch
                import open_clip
                self.torch = torch
                w = paths.TORCH_WEIGHTS
                self._torch_model, _, self._torch_pre = open_clip.create_model_and_transforms(
                    model_name, pretrained=w if os.path.isfile(w) else pretrained,
                    quick_gelu=os.path.isfile(w))
                self._torch_tok = open_clip.get_tokenizer(model_name)
                self._torch_model.eval()
                if self._onnx is None:
                    self.available, self.backend = True, "torch"
            except Exception:
                if missing:
                    print("词表有新 prompt 但 ONNX 文本向量里没有：请重跑 desktop/tools/export_onnx.py")

    # ---------------------------------------------------------------- 向量
    def _image_vec(self, pil_img):
        import numpy as np
        if self._onnx is not None:
            return self._onnx.encode_image(pil_img)
        with self.torch.no_grad():
            v = self._torch_model.encode_image(self._torch_pre(pil_img.convert("RGB")).unsqueeze(0))[0]
            return (v / v.norm()).numpy().astype(np.float32)

    def _text_vecs(self, dim, prompts):
        if dim in self._text_cache:
            return self._text_cache[dim]
        f = self._onnx.text_features(prompts) if self._onnx is not None else None
        if f is None and self._torch_model is not None:
            with self.torch.no_grad():
                t = self._torch_model.encode_text(self._torch_tok(prompts))
                f = (t / t.norm(dim=-1, keepdim=True)).numpy()
        if f is None:
            raise RuntimeError("缺少文本向量")
        self._text_cache[dim] = f
        return f

    def embed(self, pil_img):
        if not self.available:
            return None
        try:
            return self._image_vec(pil_img).tolist()
        except Exception:
            return None

    def embed_many(self, pil_imgs):
        """批量图像向量 [N,512]（已归一化）；不可用时返回 None"""
        if not self.available or not pil_imgs:
            return None
        try:
            import numpy as np
            if self._onnx is not None:
                return self._onnx.encode_images(pil_imgs)
            return np.stack([self._image_vec(im) for im in pil_imgs])
        except Exception as e:
            print("批量编码失败：", e)
            return None

    def classify(self, pil_img, vec=None):
        """零样本分类：类型 / 设计语言 / 场景，返回每维 Top3。

        算法：每个标签取其所有 prompt 的最大余弦相似度（max-over-templates，
        CLIP 官方做法）。不把同一标签的 prompt 概率求和 —— 那会让 prompt 写得
        多的标签天然占优。不做全库先验校准 —— 中小素材库上实测是负优化。
        vec：已算好的图像向量，传入可省一次推理。
        """
        if not self.available:
            return {}
        try:
            import numpy as np
            img_f = np.asarray(vec, dtype=np.float32) if vec is not None else self._image_vec(pil_img)
            out = {}
            for dim, entries in VOCAB.items():
                texts = [p for _, prompts in entries for p in prompts]
                sims = (self._text_vecs(dim, texts) @ img_f).tolist()
                scores = []
                i = 0
                for label, prompts in entries:
                    scores.append((label, max(sims[i:i + len(prompts)])))
                    i += len(prompts)
                # 转成 0-100 的相对置信度。
                # CLIP 的余弦相似度集中在 0.2~0.3，绝对值无意义，
                # 真正有判别力的是「第一名领先第二名多少」。
                ranked = sorted(scores, key=lambda t: -t[1])
                top = ranked[0][1] if ranked else 0.0
                second = ranked[1][1] if len(ranked) > 1 else 0.0
                lead = top - second
                if lead >= 0.030:
                    conf_top = 90.0
                elif lead >= 0.015:
                    conf_top = 78.0
                else:
                    conf_top = 62.0
                out[dim] = []
                for k, (label, s) in enumerate(ranked[:3]):
                    if k == 0:
                        conf = conf_top
                    else:
                        rel = max(0.0, (top - s) / lead) if lead > 1e-6 else 0.0
                        cap = conf_top - (5.0 if k == 1 else 12.0)
                        conf = min(cap, max(10.0, 88.0 - rel * 55.0))
                    out[dim].append((label, round(conf, 1)))
            return out
        except Exception as e:
            print("CLIP 分类失败：", e)
            return {}
