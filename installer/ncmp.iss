; ncmp desktop 的 Windows 安装程序（Inno Setup 6）
;
; 编译：ISCC.exe /DAppVersion=1.3.1 installer\ncmp.iss
; 产物：installer\Output\ncmp-setup.exe
; 源码目录里的 dist\ncmp desktop\ 需要先用 PyInstaller 打好（build.bat / CI）。
;
; 用法：用户在应用里点「下载安装程序」后，安装程序被下载到「下载」目录并自动
; 打开本向导、退出旧程序；用户在向导里点「下一步」完成安装（不静默替换文件）。
; 卸载时由 [UninstallRun] 先结束可能仍在托盘后台运行的主程序，无需手动先退出。

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "ncmp desktop"
#define AppExeName "ncmp desktop.exe"
#define AppPublisher "longyanbo1224-debug"
#define AppURL "https://github.com/longyanbo1224-debug/ncmp_desktop"

[Setup]
AppId={{B7C1E2A4-6F3D-4A6B-9B8E-2D5C7A9F1E30}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}/releases
VersionInfoVersion={#AppVersion}.0
DefaultDirName={autopf}\ncmp desktop
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
OutputBaseFilename=ncmp-setup
SetupIconFile=..\resources\app.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: unchecked

[Files]
Source: "..\dist\ncmp desktop\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "启动 {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; 卸载前先结束仍在托盘后台运行的主程序，否则 {app} 中的 exe/dll 被占用，卸载会留下残留
Filename: "taskkill"; Parameters: "/F /T /IM ""{#AppExeName}"""; Flags: runhidden; RunOnceId: "StopNCMPDesktop"

[UninstallDelete]
; 清掉安装目录里未被卸载器记录的文件，避免卸载后留下空壳或残留文件
Type: filesandordirs; Name: "{app}"
