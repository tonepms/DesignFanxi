# 构建 Windows 版：dist\DesignFanxi\DesignFanxi.exe（免安装目录）+ zip + 安装包（装了 Inno Setup 时）
# 用法（PowerShell，在 design-vault\desktop 目录）：
#   powershell -ExecutionPolicy Bypass -File build_win.ps1
# 需要：Python 3.10+（python.org 安装版，勾选 Add to PATH）；可选 Inno Setup 6（生成安装包）
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$Version = "1.0.0"

if (-not (Test-Path ".venv\Scripts\python.exe")) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -q --upgrade pip
.\.venv\Scripts\python.exe -m pip install -q -r requirements-build.txt

if (-not (Test-Path "..\data\clip-onnx\image_encoder.onnx")) {
  throw "缺少 ONNX 模型：先运行 tools\export_onnx.py（需要 torch），或从 Mac 上拷贝 data\clip-onnx 目录"
}

.\.venv\Scripts\python.exe tools\make_icons.py
if (Test-Path build) { Remove-Item -Recurse -Force build }
if (Test-Path dist) { Remove-Item -Recurse -Force dist }
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean DesignVault.spec

$zip = "dist\DesignFanxi-$Version-win-x64.zip"
Compress-Archive -Path "dist\DesignFanxi\*" -DestinationPath $zip -Force
Write-Host "免安装版：$zip"

$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") |
  Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) {
  & $iscc "/DMyVersion=$Version" installer.iss
  Write-Host "安装包：dist\DesignFanxi-$Version-win-x64-setup.exe"
} else {
  Write-Host "未安装 Inno Setup 6，跳过安装包（https://jrsoftware.org/isdl.php）"
}
