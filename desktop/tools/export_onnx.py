# -*- coding: utf-8 -*-
"""把 CLIP 导出成 ONNX，桌面版不再依赖 torch（安装包从 1GB+ 降到几百 MB）。

产物（写到 data/clip-onnx/）：
  image_encoder.onnx   图像编码器，输入 [N,3,224,224] float32，输出 [N,512]
  text_features.npz    词表里所有英文 prompt 的文本向量（已归一化）

只在开发机上跑一次（需要 torch + open_clip + onnx）：
  python desktop/tools/export_onnx.py
改了 vocab.py 之后要重跑，否则新 prompt 没有文本向量。
"""

import hashlib
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "app"))

import torch  # noqa: E402
import open_clip  # noqa: E402
from PIL import Image  # noqa: E402

from vocab import VOCAB, REF_QUALITY  # noqa: E402
import clip_onnx  # noqa: E402  —— 用运行时同一套预处理做对比

WEIGHTS = os.path.join(ROOT, "data", "clip-model", "open_clip_model.safetensors")
OUT = os.path.join(ROOT, "data", "clip-onnx")
os.makedirs(OUT, exist_ok=True)


class ImageEnc(torch.nn.Module):
    def __init__(self, m):
        super().__init__()
        self.m = m

    def forward(self, x):
        return self.m.encode_image(x)


def main():
    # 本地有权重就用本地的；CI 等干净环境下载 OpenAI 原版（与本地权重同一份）
    model, _, preprocess = open_clip.create_model_and_transforms(
        "ViT-B-32", pretrained=WEIGHTS if os.path.isfile(WEIGHTS) else "openai", quick_gelu=True)
    model.eval()
    tok = open_clip.get_tokenizer("ViT-B-32")

    # 1) 图像编码器
    onnx_path = os.path.join(OUT, "image_encoder.onnx")
    dummy = torch.randn(1, 3, 224, 224)
    torch.onnx.export(
        ImageEnc(model), (dummy,), onnx_path,
        input_names=["pixel_values"], output_names=["image_embeds"],
        dynamic_axes={"pixel_values": {0: "n"}, "image_embeds": {0: "n"}},
        opset_version=17, dynamo=False)
    # 权重转半精度：体积 350MB → 176MB，实测余弦 0.99999+，单图推理仍在几十毫秒
    import onnx
    from onnxruntime.transformers.float16 import convert_float_to_float16
    onnx.save(convert_float_to_float16(onnx.load(onnx_path), keep_io_types=True), onnx_path)
    print("image encoder ->", onnx_path, round(os.path.getsize(onnx_path) / 1e6, 1), "MB")

    # 2) 词表文本向量
    prompts = sorted({p for entries in VOCAB.values() for _, ps in entries for p in ps}
                     | {p for ps in REF_QUALITY.values() for p in ps})
    with torch.no_grad():
        f = model.encode_text(tok(prompts))
        f = f / f.norm(dim=-1, keepdim=True)
    np.savez(os.path.join(OUT, "text_features.npz"),
             prompts=np.array(prompts), feats=f.numpy().astype(np.float32))
    digest = hashlib.sha1(json.dumps(prompts, ensure_ascii=False).encode()).hexdigest()
    print("text features:", len(prompts), "prompts, sha1", digest[:10])

    # 3) 精度核对：ONNX 管线 vs 原 torch 管线，余弦应 ≈ 1
    import onnxruntime as ort
    sess = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
    assets = os.path.join(ROOT, "test-assets")
    worst = 1.0
    for fn in sorted(os.listdir(assets)):
        if not fn.lower().endswith((".jpg", ".png", ".jpeg")):
            continue
        im = Image.open(os.path.join(assets, fn)).convert("RGB")
        with torch.no_grad():
            a = model.encode_image(preprocess(im).unsqueeze(0))[0].numpy()
        b = sess.run(None, {"pixel_values": clip_onnx.preprocess(im)[None]})[0][0]
        cos = float(a @ b / np.linalg.norm(a) / np.linalg.norm(b))
        worst = min(worst, cos)
        print(f"  {fn}: cos={cos:.5f}")
    print("worst cosine:", round(worst, 5))
    if worst < 0.999:
        sys.exit("ONNX 与 torch 输出差异过大，检查预处理")


if __name__ == "__main__":
    main()
