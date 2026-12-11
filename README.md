<div align="center">

<img src="desktop/assets/icon.png" width="96" alt="Design Fanxi">

# Design Fanxi

**给设计师的本地素材库 + 全网找参考 + AI 生图工作台**

把散落在电脑里的设计图自动整理成「设计语言」，一键全网找同风格参考，再用参考图直接生成新图。<br>
素材只在你自己电脑上，不上传、不登录、不收费。

[功能](#功能) · [截图](#截图) · [安装](#安装) · [配置模型](#配置模型) · [从源码运行](#从源码运行) · [常见问题](#常见问题)

</div>

---

## 为什么做这个

做设计时最费时间的往往不是画，而是**找**：

- 存了几千张参考图，用的时候怎么也翻不到那张「蓝调、留白、产品居中」的海报；
- 想找同风格的参考，在花瓣、站酷、Behance、Pinterest 之间来回切，关键词怎么写都不对；
- 找到了参考，还要自己把风格描述成提示词，再去另一个工具里生图，生完的图和提示词也没地方管。

Design Fanxi 把这三步串在一个桌面应用里。

## 功能

### 🗂 本地素材库，自动整理
- 拖入文件夹即可。每张图自动分析出**类型**（海报 / 产品图 / UI / 包装…）、**设计语言**（极简 / 国潮 / 日系 / 新中式…）、**场景**、**色板**、**色调**、**版式比例**。
- 接入识图大模型后，还会写出画面描述和检索关键词；不接也能用，内置 CLIP 本地模型做零样本分类。
- 按文件夹、类型、风格、场景、色调、横竖版、尺寸、添加时间、创建时间筛选和排序。
- 库内「找相似」：基于 CLIP 向量，毫秒级。
- 多选批量改分类、移出（不删原图，可恢复）、重新识图；可监视文件夹，新图自动入库整理。
- 任意素材一键「转生图提示词」，支持中文 / Midjourney / Stable Diffusion 三种格式。

### 🔍 以图搜参考
- 选一张图，自动生成检索词（带上画面主体，不会把牛奶瓶搜成火锅），**多路并发**搜索全网，用 CLIP 按「和原图像不像」重新排序，边搜边显示。
- 两种模式：**找灵感**（同主体、同风格的优秀作品）/ **找同类**（同品类同内容）。
- 可选 16 个来源站点（Behance、Dribbble、Pinterest、花瓣、站酷、古田路9号、数英…），所选站点不够时自动从全网补齐并标注「站外」。
- 一句话补充需求（如「中秋礼盒，红金配色，要高级感，不要卡通」），AI 拆解后一起搜。
- 结果可**放大查看、收藏、加入素材库、一键作为生图参考图**。

### 🎨 创作工作台（参考图生图）
- 最多 10 张参考图，四种参考方式：**借鉴风格 / 保留主体 / 局部修改 / 自由发挥**。
- 「根据参考图写提示词」、**一键优化提示词**（一句话补全为完整画面描述，列出改动，可撤销）。
- 比例、清晰度（1K / 1.5K / 2K）、一次 1～4 张。
- **历史图库**：每张图连同提示词、参数、参考图自动保存，可搜索、筛选、一键复用当时的设置。
- **提示词库**：收藏常用提示词，标签、置顶、使用次数，一键复用。
- 默认接火山方舟 Seedream 5.5，也可以在设置里换成其他接口。

### 💻 桌面应用
- macOS（Apple 芯片 / Intel）与 Windows；用系统自带 WebView，不内置浏览器内核。
- 纯 Python 标准库 + Pillow + onnxruntime + SQLite，前端原生 HTML + JS，**不依赖 torch、Node**。

## 截图

| 素材库 | 创作工作台 |
|---|---|
| ![素材库](docs/screenshots/library.jpg) | ![创作工作台](docs/screenshots/studio.jpg) |
| **历史图库** | **提示词库** |
| ![历史图库](docs/screenshots/gallery.jpg) | ![提示词库](docs/screenshots/prompts.jpg) |

## 安装

在 [Releases](../../releases) 下载对应系统的安装包（还没有发布时，可以按下面的方法自己打包）：

| 系统 | 文件 | 说明 |
|---|---|---|
| macOS（Apple 芯片） | `DesignFanxi-x.y.z-mac-arm64.dmg` | 打开后拖进「应用程序」 |
| macOS（Intel） | `DesignFanxi-x.y.z-mac-x86_64.dmg` | 同上 |
| Windows 10/11 | `DesignFanxi-x.y.z-win-x64-setup.exe` | 双击安装，不需要管理员权限 |

> macOS 版没有 Apple 签名，第一次打开请**右键 → 打开**。<br>
> Windows 首次运行若提示「未知发布者」，点「更多信息 → 仍要运行」；打开是白屏的话安装 [WebView2 运行时](https://developer.microsoft.com/microsoft-edge/webview2/)。

**自己打包**

- GitHub Actions：Fork 本仓库 → Actions → **Build desktop** → Run workflow，三个平台的安装包会出现在运行页面底部的 Artifacts 里。
- macOS 本机：`cd desktop && ./build_mac.sh`
- Windows 本机：双击根目录的 `Windows一键打包.bat`（需要 Python 3.12；装了 Inno Setup 6 会额外生成 setup.exe），详见 `Windows打包说明.txt`。
- 打包前需要先导出 CLIP 的 ONNX 模型，见下方「从源码运行」第一步；GitHub Actions 会自动完成。

## 配置模型

所有模型都是**可选**的：不配置也能用素材库、本地分类、库内找相似和全网搜图。

在应用右上「⚙ 设置」里填写（任何 OpenAI 兼容接口都可以，界面里有常用服务商预设）：

| 用途 | 推荐 | 不配置时 |
|---|---|---|
| 识图（整理素材、写提示词、优化提示词） | 豆包（火山方舟）、通义千问 VL、智谱 GLM-4V | 用本地 CLIP 分类 |
| 文本（拆解补充需求） | 留空即复用识图模型 | 用本地规则拆解 |
| 生图（创作工作台） | 火山方舟 Seedream 5.5；识图用火山方舟时自动复用同一把密钥 | 创作功能不可用 |

密钥只保存在本机数据目录的 `config.json` 里，只会发给你自己配置的模型服务商。

**数据存放位置**

| 内容 | macOS | Windows |
|---|---|---|
| 素材库、缩略图、设置 | `~/Library/Application Support/DesignVault/` | `%APPDATA%\DesignVault\` |
| 生成的作品、收藏的参考图 | `~/Pictures/Design Fanxi 作品/` | `图片\Design Fanxi 作品\` |

原图不会被复制，库里只记录原图路径；卸载应用不会删除数据。

## 从源码运行

```bash
git clone https://github.com/tonepms/DesignFanxi.git
cd DesignFanxi
python3 -m venv .venv && source .venv/bin/activate
pip install -r app/requirements.txt

# 1. 第一次需要导出 CLIP 的 ONNX 模型（需要 torch，只做一次，产物约 170MB，在 data/clip-onnx/）
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install open_clip_torch onnx onnxscript
python desktop/tools/export_onnx.py

# 2. 启动并扫描素材目录
python app/server.py --port 8111 /path/to/你的素材目录
# 浏览器打开 http://127.0.0.1:8111
```

桌面版入口是 `desktop/main.py`（另需 `pip install pywebview`）。

小技巧：`http://127.0.0.1:8111/#studio=gallery` 可以直接打开创作工作台的某一页（`create` / `gallery` / `plib` / `favs`）。

### 项目结构

```
app/
  server.py      HTTP 服务、索引流水线、检索编排、视觉重排序、创作任务
  analyzer.py    色板 / 构图 / CLIP 引擎
  clip_onnx.py   ONNX 推理
  vocab.py       设计语言词表（可自行增删，改完需重新导出 ONNX）
  websearch.py   来源站点、多路搜索、结果过滤
  vlm_client.py  识图、提示词生成、提示词优化
  llm_client.py  补充需求拆解
  imagegen.py    生图接口（Seedream）
  store.py       SQLite 存储
  static/        前端（原生 HTML + JS，无构建步骤）
desktop/         桌面版入口、PyInstaller 配置、安装包脚本、图标
docs/            截图
.github/         三平台自动打包
```

## 常见问题

**全网搜图用的是什么？**
基于必应图片搜索的公开结果页，按需请求、限制并发；页面里只显示缩略图并链接回原网页，不绕过任何网站的防盗链或 robots 规则。搜索结果仅供个人学习和找灵感，图片版权归原作者所有，商用请联系原作者。

**生图收费吗？**
Design Fanxi 本身免费开源；生图按你所用服务商的价格计费（例如火山方舟 Seedream 按张计费，以官方账单为准）。

**素材会上传吗？**
不会。素材、缩略图、数据库都在本机。只有你主动使用识图 / 生图功能时，相应的图片才会发给你配置的模型服务商。

**分类不准怎么办？**
接一个识图大模型会准很多；单张或多选后也可以手动改分类，手动改的不会被重新识图覆盖。

## 参与贡献

欢迎提 Issue 和 PR：新的来源站点、更好的分类词表、更多生图模型的适配、界面和交互改进都很需要。

## 许可证

[MIT](LICENSE)
