; Inno Setup script for Voice Assistant.
;
; Build it with ..\build_installer.ps1 — that script produces the PyInstaller
; onedir output first and passes the version in, so the installer version can
; never drift from config.APP_VERSION.
;
; Upgrades: AppId is what makes "just run the newer installer" work. Inno finds
; the previous install by AppId, reuses its directory, and replaces the files in
; place. User data lives in %APPDATA%\voice-assistant and is never touched, so
; settings, vocabulary, history and downloaded voices survive an upgrade.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
; Overridable so the script can be syntax-checked against a stub folder without
; recompressing the whole 750 MB payload.
#ifndef SourceDir
  #define SourceDir "..\dist\VoiceAssistant"
#endif

#define AppName        "Voice Assistant"
#define AppPublisher   "Voice Assistant"
#define AppExeName     "VoiceAssistant.exe"

[Setup]
; Never change AppId — it is the identity used to find and upgrade an existing
; installation. A new GUID would install a second copy alongside the old one.
AppId={{8F2A6C31-4B7D-4E5A-9C18-2D6E7F3B1A94}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}

DefaultDirName={autopf}\VoiceAssistant
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
AllowNoIcons=yes

; Per-user install by default: no UAC prompt, and updating is a double-click.
; The user can still elevate from the wizard to install for everyone.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

; Deliberately no AppMutex. The app autostarts with Windows, so at upgrade time
; it is almost always running — and AppMutex turns that into a dead end: setup
; stops and demands the user hunt down the tray icon and quit it by hand (and a
; silent upgrade just fails with exit code 1). PrepareToInstall below closes the
; running copy itself, politely first, so "run the new installer" is all it takes.
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll,*.pyd
RestartApplications=no

ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

OutputDir=..\dist_installer
OutputBaseFilename=VoiceAssistant-{#AppVersion}-setup
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}

WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
; The payload is ~750 MB of ML runtimes; without this the compressor runs out
; of address space on 32-bit ISCC.
LZMAUseSeparateProcess=yes
DisableWelcomePage=no

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
ru.LaunchAtLogin=Запускать вместе с Windows
ru.DesktopIcon=Создать ярлык на рабочем столе
ru.LaunchNow=Запустить Voice Assistant
ru.SyncedFolder=Эта папка синхронизируется облачным клиентом (OneDrive, Dropbox и т.п.).%n%nОблачный клиент блокирует файлы моделей, из-за чего чтение вслух будет падать.%n%nВыберите обычную локальную папку, например C:\VoiceAssistant.
ru.RemoveData=Удалить также настройки, словарь, историю и скачанные голоса?%n%nВыберите «Нет», если планируете установить программу заново.%n%nМодели распознавания речи хранятся в общем кэше Hugging Face и остаются в любом случае.
en.LaunchAtLogin=Start with Windows
en.DesktopIcon=Create a desktop shortcut
en.LaunchNow=Launch Voice Assistant
en.SyncedFolder=This folder is synchronised by a cloud client (OneDrive, Dropbox, etc.).%n%nThe sync client locks the model files, which makes read-aloud crash.%n%nPlease choose an ordinary local folder, for example C:\VoiceAssistant.
en.RemoveData=Also remove settings, vocabulary, history and downloaded voices?%n%nChoose No if you plan to reinstall.%n%nSpeech recognition models live in the shared Hugging Face cache and are kept either way.

[Tasks]
Name: "startup"; Description: "{cm:LaunchAtLogin}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "desktopicon"; Description: "{cm:DesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchNow}"; Flags: nowait postinstall skipifsilent

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  RunValue = 'VoiceAssistant';
  DataDirRel = 'voice-assistant';
  { Title of the app's hidden tkinter root — see SHUTDOWN_WINDOW_TITLE in main.py.
    Unique on purpose: the window class is the generic 'TkTopLevel', so matching
    on class would also hit unrelated Tk applications. }
  ShutdownWindow = 'VoiceAssistantShutdownListener';
  WM_CLOSE = 16;

function PostMessage(hWnd: HWND; Msg: UINT; wParam: Longint; lParam: Longint): BOOL;
  external 'PostMessageW@user32.dll stdcall';

function IsSyncedFolder(Path: String): Boolean;
var
  Lower: String;
  I: Integer;
  Markers: array[0..4] of String;
begin
  Markers[0] := 'onedrive';
  Markers[1] := '\dropbox';
  Markers[2] := 'google drive';
  Markers[3] := '\yandexdisk';
  Markers[4] := '\яндексдиск';
  Lower := Lowercase(Path);
  Result := False;
  for I := 0 to 4 do
    if Pos(Markers[I], Lower) > 0 then
      Result := True;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  { The app already warns about this at runtime, but by then the user has a
    broken install. Catch it while the folder is still a choice. }
  if (CurPageID = wpSelectDir) and IsSyncedFolder(WizardDirValue) then
  begin
    MsgBox(ExpandConstant('{cm:SyncedFolder}'), mbError, MB_OK);
    Result := False;
  end;
end;

function IsAppRunning: Boolean;
var
  ResultCode: Integer;
begin
  { tasklist filters on image name and reports "INFO: No tasks..." when there is
    no match; /NH + FI is the cheapest reliable probe available to [Code]. }
  Result := False;
  if Exec(ExpandConstant('{cmd}'),
          '/C tasklist /FI "IMAGENAME eq {#AppExeName}" /NH | find /I "{#AppExeName}" > nul',
          '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Result := (ResultCode = 0);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
  Waited: Integer;
  Wnd: HWND;
begin
  Result := '';
  if not IsAppRunning then
    Exit;

  { Polite first: post WM_CLOSE straight to the app's hidden root, which main.py
    maps to a clean shutdown of the tray, hotkey thread and recorder. }
  Wnd := FindWindowByWindowName(ShutdownWindow);
  if Wnd <> 0 then
    PostMessage(Wnd, WM_CLOSE, 0, 0);

  Waited := 0;
  while (Waited < 8000) and IsAppRunning do
  begin
    Sleep(400);
    Waited := Waited + 400;
    { A second copy could have been started, or the window may have appeared
      late; keep asking while we wait. }
    Wnd := FindWindowByWindowName(ShutdownWindow);
    if Wnd <> 0 then
      PostMessage(Wnd, WM_CLOSE, 0, 0);
  end;

  { Still there — it is a tray app with no unsaved state (settings are written
    on change), so terminating is safe and beats failing the upgrade. }
  if IsAppRunning then
  begin
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM "{#AppExeName}"',
         '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Sleep(1000);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Existing: String;
begin
  if CurStep <> ssPostInstall then
    Exit;

  if WizardIsTaskSelected('startup') then
    RegWriteStringValue(HKCU, RunKey, RunValue, '"' + ExpandConstant('{app}\{#AppExeName}') + '"')
  else if RegQueryStringValue(HKCU, RunKey, RunValue, Existing) then
    { Autostart was switched on inside the app, not here. Leave it enabled, but
      repoint it at the new location in case the install folder changed. }
    RegWriteStringValue(HKCU, RunKey, RunValue, '"' + ExpandConstant('{app}\{#AppExeName}') + '"');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;

  RegDeleteValue(HKCU, RunKey, RunValue);

  DataDir := ExpandConstant('{userappdata}\' + DataDirRel);
  if DirExists(DataDir) then
    { SuppressibleMsgBox, not MsgBox: under /VERYSILENT a plain MsgBox returns
      the type's default, which for MB_YESNO is IDYES — a silent uninstall would
      wipe settings, vocabulary, history and downloaded voices with no prompt.
      Keeping the data is the only safe unattended answer. }
    if SuppressibleMsgBox(ExpandConstant('{cm:RemoveData}'), mbConfirmation, MB_YESNO, IDNO) = IDYES then
      DelTree(DataDir, True, True, True);
end;
