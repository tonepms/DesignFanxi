# Design Fanxi 桌面版

本地 HTTP 服务（与网页版同一套代码，随机端口、只监听本机）+ 系统 WebView 窗口：

- macOS 用 WKWebView
- Windows 用 WebView2（Win10/11 一般已经自带）

体积约 300MB，主要是 CLIP 的 ONNX 模型。

## 安装

**macOS**：打开 `DesignFanxi-1.0.0-mac-arm64.dmg`，把 Design Fanxi 拖进「应用程序」。

- 没有用 Apple 开发者证书签名，**第一次打开要右键 → 打开 → 打开**；如果还是被拦截，到「系统设置 → 隐私与安全性」里点「仍要打开」
- arm64 包只能在 Apple 芯片（M1 及更新）上运行；Intel Mac 需要 x86_64 包（用 GitHub Actions 构建，见下文）

**Windows**：运行 `DesignFanxi-1.0.0-win-x64-setup.exe`，不需要管理员权限；也可以直接解压 zip 免安装版，运行 `DesignFanxi.exe`。

- 首次运行时 SmartScreen 可能提示「未知发布者」，点「更多信息 → 仍要运行」
- 极少数精简版 Win10 没有 WebView2，需要先安装 Microsoft Edge WebView2 Runtime

## 数据放在哪

| 系统 | 位置 |
|---|---|
| macOS | `~/Library/Application Support/DesignVault/` |
| Windows | `%APPDATA%\DesignVault\` |

目录里有素材库数据库 `vault.db`、缩略图 `thumbs/`、模型配置 `config.json`（含 API 密钥，仅本人可读）和日志 `logs/app.log`。

卸载应用不会删除这些数据。原图不会被复制，库里只记录原图路径。

## 构建

前提：仓库里有 `data/clip-onnx/`。没有的话，先在装了 torch 和 open_clip 的环境里运行 `python desktop/tools/export_onnx.py`。

```bash
# macOS（产物：desktop/dist/Design Fanxi.app 和 .dmg）
cd design-vault/desktop && ./build_mac.sh
```

```powershell
# Windows（产物：dist\DesignFanxi\、zip，装了 Inno Setup 6 时还会生成 setup.exe）
cd design-vault\desktop; powershell -ExecutionPolicy Bypass -File build_win.ps1
```

PyInstaller 不能跨平台编译：Windows 包必须在 Windows 上构建。没有 Windows 电脑时，可以用 GitHub Actions：

1. 把 `design-vault` 作为仓库根目录推到 GitHub
2. 进入 Actions → **Build desktop** → Run workflow
3. 构建完成后，在运行页面的 Artifacts 里下载 macOS arm64、macOS Intel 和 Windows 三个包

推送 `v*` 标签时也会自动构建。CI 会现场从 OpenAI 原版权重导出 ONNX 模型，并逐张核对精度。

## 开发时直接运行窗口版

```bash
cd design-vault && desktop/.venv/bin/python desktop/main.py
```

开发模式下数据仍然用 `design-vault/data/`，和网页版 `app/server.py` 共用同一个库。注意不要同时开两个进程写同一个库。
