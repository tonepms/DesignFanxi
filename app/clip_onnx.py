# -*- coding: utf-8 -*-
"""CLIP 的 ONNX 推理后端：只依赖 onnxruntime + numpy + PIL，不需要 torch。

图像：ONNX 图像编码器现场算
文本：词表 prompt 的向量在导出时预先算好（text_features.npz），运行时直接查表
"""

import os

import numpy as np
from PIL import Image

_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
SIZE = 224


def preprocess(img):
    """与 open_clip ViT-B-32 一致：短边缩放到 224（bicubic）→ 中心裁剪 → 归一化。返回 [3,224,224]"""
    im = img.convert("RGB")
    w, h = im.size
    s = SIZE / min(w, h)
    nw, nh = max(SIZE, round(w * s)), max(SIZE, round(h * s))
    im = im.resize((nw, nh), Image.BICUBIC)
    left, top = (nw - SIZE) // 2, (nh - SIZE) // 2
    im = im.crop((left, top, left + SIZE, top + SIZE))
    arr = np.asarray(im, dtype=np.float32) / 255.0
    arr = (arr - _MEAN) / _STD
    return arr.transpose(2, 0, 1).copy()


class OnnxClip:
    def __init__(self, model_dir):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
        self.sess = ort.InferenceSession(
            os.path.join(model_dir, "image_encoder.onnx"), opts,
            providers=["CPUExecutionProvider"])
        tf = np.load(os.path.join(model_dir, "text_features.npz"))
        self.text = {str(p): f for p, f in zip(tf["prompts"], tf["feats"])}

    def encode_image(self, pil_img):
        v = self.sess.run(None, {"pixel_values": preprocess(pil_img)[None]})[0][0]
        return v / (np.linalg.norm(v) or 1.0)

    def encode_images(self, pil_imgs, batch=16):
        """批量编码，返回 [N,512] 归一化向量（重排序时一次几十张，比逐张快）"""
        out = []
        for i in range(0, len(pil_imgs), batch):
            x = np.stack([preprocess(im) for im in pil_imgs[i:i + batch]])
            v = self.sess.run(None, {"pixel_values": x})[0]
            out.append(v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-8))
        return np.concatenate(out) if out else np.zeros((0, 512), np.float32)

    def text_features(self, prompts):
        """返回 [N,512]；有 prompt 不在预计算表里时返回 None（需重新导出）"""
        try:
            return np.stack([self.text[p] for p in prompts])
        except KeyError:
            return None
