; ncmp desktop 的 Windows 安装程序（Inno Setup 6）
;
; 编译：ISCC.exe /DAppVersion=1.3.1 installer\ncmp.iss
; 产物：installer\Output\ncmp-setup.exe
; 源码目录里的 dist\ncmp desktop\ 需要先用 PyInstaller 打好（build.bat / CI）。
;
; 静默更新参数（由 app/updater.py 传入）：
;   /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS
;   /NCMPUPDATE=1 /NCMPVERSION=v1.3.1
; 装完写 %TEMP%\ncmp-update-result.json，新版启动时读一次用来提示成功/失败。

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
Filename: "{app}\{#AppExeName}"; Flags: nowait; Check: IsSilentUpdate

[Code]
var
  UpdateMode: Boolean;
  UpdateVersion: string;
  UpdateSucceeded: Boolean;

function ParamValue(const Prefix: string): string;
var
  I: Integer;
  P: string;
begin
  Result := '';
  for I := 1 to ParamCount do
  begin
    P := ParamStr(I);
    if CompareText(Copy(P, 1, Length(Prefix)), Prefix) = 0 then
      Result := Copy(P, Length(Prefix) + 1, Length(P));
  end;
end;

function IsSilentUpdate(): Boolean;
begin
  Result := UpdateMode;
end;

procedure WriteUpdateResult(Ok: Boolean; const Err: string);
var
  Path, Json, OkText, Detail: string;
begin
  Path := GetEnv('TEMP');
  if Path = '' then
    Exit;
  if Copy(Path, Length(Path), 1) <> '\' then
    Path := Path + '\';
  Path := Path + 'ncmp-update-result.json';

  Detail := Err;
  StringChangeEx(Detail, '\', '\\', True);
  StringChangeEx(Detail, '"', '\"', True);
  StringChangeEx(Detail, #13#10, ' ', True);
  StringChangeEx(Detail, #10, ' ', True);
  StringChangeEx(Detail, #13, ' ', True);

  if Ok then
    OkText := 'true'
  else
    OkText := 'false';
  Json := '{"ok":' + OkText + ',"version":"' + UpdateVersion +
          '","error":"' + Detail + '"}';
  SaveStringToFile(Path, Json, False);
end;

function InitializeSetup(): Boolean;
begin
  UpdateMode := CompareText(ParamValue('/NCMPUPDATE='), '1') = 0;
  UpdateVersion := ParamValue('/NCMPVERSION=');
  UpdateSucceeded := False;
  Result := True;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and UpdateMode then
  begin
    UpdateSucceeded := True;
    WriteUpdateResult(True, '');
  end;
end;

procedure DeinitializeSetup();
begin
  if UpdateMode and (not UpdateSucceeded) then
    WriteUpdateResult(False, '安装程序未能完成替换（可能旧版本仍在运行）');
end;
