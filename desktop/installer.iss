; Inno Setup 安装脚本（Windows 安装包）。由 build_win.ps1 调用：ISCC /DMyVersion=1.0.0 installer.iss
#ifndef MyVersion
  #define MyVersion "1.0.0"
#endif

[Setup]
AppId={{6C7E4C2A-3B1D-4E8A-9D2F-DE51A7A0B001}
AppName=Design Fanxi
AppVersion={#MyVersion}
AppPublisher=Design Fanxi
DefaultDirName={autopf}\Design Fanxi
DefaultGroupName=Design Fanxi
; 装到当前用户目录，不需要管理员权限
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=dist
OutputBaseFilename=DesignFanxi-{#MyVersion}-win-x64-setup
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\DesignFanxi.exe
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern

[Languages]
; 安装向导界面用英文（Inno Setup 默认不带简体中文语言包）；开始菜单和桌面上的名称仍是中文
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\DesignFanxi\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Design Fanxi"; Filename: "{app}\DesignFanxi.exe"
Name: "{group}\卸载 Design Fanxi"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Design Fanxi"; Filename: "{app}\DesignFanxi.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\DesignFanxi.exe"; Description: "{cm:LaunchProgram,Design Fanxi}"; Flags: nowait postinstall skipifsilent
; 素材库数据在 %APPDATA%\DesignVault，卸载时保留（重装后库还在）
