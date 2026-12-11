# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 配置（macOS 出 .app，Windows 出带 exe 的目录）。在 desktop/ 目录下运行：
#   pyinstaller --noconfirm DesignVault.spec
import os
import sys

HERE = os.path.abspath(SPECPATH)
ROOT = os.path.dirname(HERE)
APP = os.path.join(ROOT, "app")
VERSION = "1.0.0"

assert os.path.isfile(os.path.join(ROOT, "data", "clip-onnx", "image_encoder.onnx")), \
    "缺少 ONNX 模型：先运行 desktop/tools/export_onnx.py"

a = Analysis(
    [os.path.join(HERE, "main.py")],
    pathex=[APP],
    datas=[
        (os.path.join(APP, "static"), "static"),
        (os.path.join(ROOT, "data", "clip-onnx"), "clip-onnx"),
    ],
    hiddenimports=["server", "analyzer", "clip_onnx", "config", "llm_client", "paths",
                   "store", "vlm_client", "vocab", "websearch", "imagegen"],
    # 桌面版走 ONNX，torch 系列一个都不要打进去（会多出 1GB）
    excludes=["torch", "torchvision", "open_clip", "onnx", "onnxscript", "tkinter",
              "matplotlib", "IPython", "pytest", "scipy", "pandas"],
    noarchive=False,
)
pyz = PYZ(a.pure)

icon = os.path.join(HERE, "assets", "icon.icns" if sys.platform == "darwin" else "icon.ico")

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="DesignFanxi",
    console=False,
    icon=icon,
    version=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="DesignFanxi")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Design Fanxi.app",
        icon=icon,
        bundle_identifier="com.designvault.desktop",   # 改名后保留旧标识：系统授权、单实例和数据都接得上
        version=VERSION,
        info_plist={
            "CFBundleDisplayName": "Design Fanxi",
            "CFBundleName": "Design Fanxi",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            "NSHumanReadableCopyright": "Design Fanxi",
            # 访问下载/文稿/桌面等目录时系统弹窗里显示的说明
            "NSDownloadsFolderUsageDescription": "需要读取下载目录中的图片素材进行解析。",
            "NSDocumentsFolderUsageDescription": "需要读取文稿目录中的图片素材进行解析。",
            "NSDesktopFolderUsageDescription": "需要读取桌面上的图片素材进行解析。",
        },
    )
