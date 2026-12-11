@echo off
chcp 65001 >nul
title Design Fanxi - Windows 打包
cd /d "%~dp0desktop"
echo ==========================================
echo   Design Fanxi Windows 安装包一键打包
echo ==========================================
echo.
where python >nul 2>nul
if errorlevel 1 (
  echo [缺少 Python] 请先安装 Python 3.12：https://www.python.org/downloads/
  echo 安装时务必勾选 "Add python.exe to PATH"，装好后重新双击本文件。
  echo.
  pause
  exit /b 1
)
if not exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" if not exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" (
  echo [提示] 没检测到 Inno Setup 6，这次只会生成免安装的 zip 版。
  echo        想要 setup.exe 安装程序，请先安装：https://jrsoftware.org/isdl.php
  echo.
)
echo 开始打包，第一次要下载依赖，大约 5~15 分钟……
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File build_win.ps1
if errorlevel 1 (
  echo.
  echo 打包失败，请把上面的报错截图发给我。
  pause
  exit /b 1
)
echo.
echo 完成！产物在 desktop\dist 文件夹里：
echo   DesignFanxi-1.0.0-win-x64-setup.exe  安装程序（装了 Inno Setup 才有）
echo   DesignFanxi-1.0.0-win-x64.zip        免安装版，解压后运行 DesignFanxi.exe
explorer "%~dp0desktop\dist"
pause
