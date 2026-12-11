#!/bin/bash
# 构建 macOS 版：dist/Design Fanxi.app + dist/DesignFanxi-<版本>-mac-<架构>.dmg
# 用法：cd design-vault/desktop && ./build_mac.sh
# 产物架构 = 构建机所用 Python 的架构（Apple 芯片 → arm64，Intel → x86_64）
set -euo pipefail
cd "$(dirname "$0")"
VERSION=1.0.0
PY=${PYTHON:-python3}

if [ ! -x .venv/bin/python ]; then
  "$PY" -m venv .venv
fi
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements-build.txt

if [ ! -f ../data/clip-onnx/image_encoder.onnx ]; then
  echo "缺少 ONNX 模型：先在装有 torch 的环境运行 tools/export_onnx.py" >&2
  exit 1
fi

.venv/bin/python tools/make_icons.py
rm -rf build dist
.venv/bin/pyinstaller --noconfirm --clean DesignVault.spec

APP="dist/Design Fanxi.app"
# 没有开发者证书时做 ad-hoc 签名：Apple 芯片上未签名的程序无法运行
codesign --force --deep --sign - "$APP"

ARCH=$(.venv/bin/python -c "import platform;print(platform.machine())")
DMG="dist/DesignFanxi-${VERSION}-mac-${ARCH}.dmg"
STAGE=$(mktemp -d)
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "Design Fanxi" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
rm -rf "$STAGE"
du -sh "$APP" "$DMG"
echo "完成：$DMG"
