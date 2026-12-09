; Inno Setup 脚本 —— 音频下载器安装包
; 编译：ISCC.exe installer.iss
; 输出：installer_output\音频下载器_Setup.exe

#define AppName "音频下载器"
#define AppVersion "1.0.1"
#define AppPublisher "音频下载器 开源社区"
#define AppExeName "音频下载器.exe"
#define SourceDir "_install_src"

[Setup]
; 用 GUID 保证升级时能识别是同一个程序
AppId={{A7E3C2B1-9F4D-4E6A-B8C5-27D6F91A3E42}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
AllowNoIcons=yes
OutputDir=installer_output
OutputBaseFilename=音频下载器_Setup_{#AppVersion}
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; 中文支持
LanguageDetectionMethod=locale
ShowLanguageDialog=no
; 需要管理员权限才能装到 Program Files
PrivilegesRequired=admin
; 允许静默安装： /VERYSILENT
DisableProgramGroupPage=yes
; 版本比较
VersionInfoVersion={#AppVersion}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} 安装程序
ArchitecturesInstallIn64BitMode=x64

[Languages]
Name: "chinese"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式:"; Flags: unchecked
Name: "quicklaunchicon"; Description: "创建快速启动栏快捷方式"; GroupDescription: "快捷方式:"; Flags: unchecked

[Files]
; 主程序与运行库
Source: "{#SourceDir}\{#AppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
; 可写的 tools：node 运行时 + bgutil PO Token 插件（YouTube 风控需要）
Source: "{#SourceDir}\tools\*"; DestDir: "{app}\tools"; Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist
; 使用说明
Source: "README.md"; DestDir: "{app}"; DestName: "README.md"; Flags: ignoreversion

[Dirs]
; 运行时目录，安装时创建好，避免 Program Files 权限问题
Name: "{app}\downloads"; Flags: uninsalwaysuninstall

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\{#AppExeName}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
; 安装完可选立即启动
Filename: "{app}\{#AppExeName}"; Description: "立即运行 {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 卸载时删除运行时产生的数据
Type: filesandordirs; Name: "{app}\analyze_cache.json"
Type: filesandordirs; Name: "{app}\desktop.log"
Type: filesandordirs; Name: "{app}\cookies.txt"
Type: filesandordirs; Name: "{app}\_nbcache"
Type: filesandordirs; Name: "{app}\downloads"

[Messages]
chinese.BeveledLabel=开源软件
english.BeveledLabel=Open Source

[CustomMessages]
chinese.AppRunning={%1} 正在运行。请关闭后再继续卸载。
