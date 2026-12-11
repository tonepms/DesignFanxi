# -*- coding: utf-8 -*-
"""路径统一出口：开发模式 vs 打包后的桌面应用。

- 只读资源（前端页面、ONNX 模型）：打包后在 PyInstaller 解包目录里
- 可写数据（数据库、缩略图、配置）：打包后放用户目录，不能写进 .app / Program Files
    macOS   ~/Library/Application Support/DesignVault
    Windows %APPDATA%\\DesignVault
    Linux   ~/.local/share/DesignVault
- 开发模式保持原来的 design-vault/data，不影响现有库
- 环境变量 DESIGN_VAULT_DATA 可强制指定数据目录
"""

import os
import sys

FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP_DIR)

if FROZEN:
    RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    STATIC_DIR = os.path.join(RES_DIR, "static")
    ONNX_DIR = os.path.join(RES_DIR, "clip-onnx")
    TEST_ASSETS = ""
else:
    RES_DIR = ROOT
    STATIC_DIR = os.path.join(APP_DIR, "static")
    ONNX_DIR = os.path.join(ROOT, "data", "clip-onnx")
    TEST_ASSETS = os.path.join(ROOT, "test-assets")


def _user_data_dir():
    if sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    elif os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~\\AppData\\Roaming")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    # 应用已改名 Design Fanxi；数据目录沿用旧名，升级后素材库、设置都还在
    return os.path.join(base, "DesignVault")


DATA_DIR = os.environ.get("DESIGN_VAULT_DATA") or (
    _user_data_dir() if FROZEN else os.path.join(ROOT, "data"))
THUMB_DIR = os.path.join(DATA_DIR, "thumbs")
DB_PATH = os.path.join(DATA_DIR, "vault.db")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
# torch 版权重只在开发模式用（打包版走 ONNX）
TORCH_WEIGHTS = os.path.join(ROOT, "data", "clip-model", "open_clip_model.safetensors")

os.makedirs(THUMB_DIR, exist_ok=True)

# 创作工作台的作品目录：桌面版放「图片」文件夹里方便找；开发模式和指定了数据目录时放数据目录下
if FROZEN and not os.environ.get("DESIGN_VAULT_DATA"):
    CREATE_DIR = os.path.join(os.path.expanduser("~/Pictures"), "Design Fanxi 作品")
else:
    CREATE_DIR = os.path.join(DATA_DIR, "creations")
