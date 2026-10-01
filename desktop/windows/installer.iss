; Inno Setup 6.3+. Compiled only after the frozen application smoke tests pass.
; AppSource/PackageOutput/AppVersion/IconFile are supplied by build.py.
#ifndef AppSource
  #error Run desktop/windows/build.py to prepare the tested application first.
#endif

[Setup]
AppId={{3C36BB95-BAD7-430B-B476-151D437454B4}
AppName=文献桥
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}.0
AppPublisher=Wenxianqiao
DefaultDirName={code:DefaultInstallDir}
DefaultGroupName=文献桥
DisableDirPage=no
UsePreviousAppDir=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
WizardStyle=modern
OutputDir={#PackageOutput}
OutputBaseFilename=Wenxianqiao-{#AppVersion}-windows-x64-Setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\Wenxianqiao.exe
Compression=lzma2
SolidCompression=yes
CloseApplications=no
RestartApplications=no
AppMutex=Local\Wenxianqiao.Desktop,Local\Wenxianqiao.Engine
Uninstallable=yes

[Tasks]
Name: desktopicon; Description: "创建桌面快捷方式 / Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "{#AppSource}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\文献桥"; Filename: "{app}\Wenxianqiao.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\文献桥"; Filename: "{app}\Wenxianqiao.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\Wenxianqiao.exe"; Description: "启动文献桥 / Launch Wenxianqiao"; Flags: nowait postinstall skipifsilent

[Code]
function DefaultInstallDir(Param: String): String;
begin
  if DirExists('D:\') then
    Result := 'D:\Apps\Wenxianqiao'
  else
    Result := ExpandConstant('{localappdata}\Programs\Wenxianqiao');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Target, UserData: String;
begin
  Result := True;
  if CurPageID = wpSelectDir then
  begin
    Target := AddBackslash(ExpandFileName(WizardDirValue));
    UserData := AddBackslash(ExpandConstant('{localappdata}\AbleSci Helper'));
    { Do not install over a drive root or the account/task data directory. }
    if (CompareText(Target, AddBackslash(ExtractFileDrive(Target))) = 0) or
       (Pos(Lowercase(UserData), Lowercase(Target)) = 1) then
    begin
      MsgBox('请选择独立的应用文件夹，不要选择磁盘根目录或文献桥数据目录。' + #13#10 +
             'Choose a dedicated application folder, not a drive root or the data folder.', mbError, MB_OK);
      Result := False;
    end;
  end;
end;

{ Deliberately no InstallDelete/UninstallDelete entries: user data lives outside
  the application and must survive upgrades and uninstall. No force-kill hooks. }
