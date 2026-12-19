; Forex Insight installer (Inno Setup 6)
; Build with Code\build\build.ps1; it passes /DAppSource=<PyInstaller output folder>.
; Output: <project>\Installer\ForexInsight-Setup-<ver>.exe

#ifndef AppSource
  #define AppSource AddBackslash(GetEnv("TEMP")) + "ForexInsightBuild\dist\ForexInsight"
#endif

#define AppName "Forex Insight"
; build.ps1 passes AppVersion from APP_VERSION in common.py.
#ifndef AppVersion
  #define AppVersion "1.1.0"
#endif
#define AppExe "ForexInsight.exe"
#define AppId "ForexInsight"
#define AppPublisher "Forex Insight"
#define MT5Url "https://download.mql5.com/cdn/web/metaquotes.software.corp/mt5/mt5setup.exe"

[Setup]
AppId={{23DBC026-4D4C-46E9-93C1-268A5E412AD0}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\Installer
OutputBaseFilename=ForexInsight-Setup-{#AppVersion}
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup
WizardStyle=modern
WizardSmallImageFile=artwork\wizard-small.bmp,artwork\wizard-small@2x.bmp
WizardImageFile=artwork\wizard-large.bmp,artwork\wizard-large@2x.bmp
Compression=lzma2/max
SolidCompression=yes
CloseApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel2=This will install [name/ver] on your computer.%n%n[name] shows live market prices (gold, oil, forex, crypto, indices and more) right on your Windows taskbar, streamed from the MetaTrader 5 desktop terminal.%n%nSetup will help you install MetaTrader 5 and connect a free demo account.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#AppSource}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; A shortcut directly in Start > All apps is what Windows Search indexes.
; AppUserModelID matches the app's own ID so the taskbar groups it correctly.
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppId}"; Comment: "Live market prices on your taskbar"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppId}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\{#AppId}"; Flags: uninsdeletekey

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName} and connect your demo account"; Flags: nowait postinstall skipifsilent
; Silent installs are automatic updates (updater.py): start the new version straight away.
Filename: "{app}\{#AppExe}"; Flags: nowait skipifnotsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im {#AppExe}"; Flags: runhidden; RunOnceId: "KillApp"

[Code]
var
  MT5Page: TWizardPage;
  DownloadPage: TDownloadWizardPage;
  StatusLabel, DetailLabel: TNewStaticText;
  DownloadButton, BrowseButton, RecheckButton: TNewButton;
  TerminalPath: String;
  InstallerLaunched: Boolean;

function CheckTerminal(Dir: String): String;
begin
  Result := '';
  if (Dir <> '') and FileExists(AddBackslash(Dir) + 'terminal64.exe') then
    Result := AddBackslash(Dir) + 'terminal64.exe';
end;

function ScanUninstallKeys(RootKey: Integer): String;
var
  Names: TArrayOfString;
  I: Integer;
  Key, DisplayName, Location: String;
begin
  Result := '';
  if not RegGetSubkeyNames(RootKey, 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', Names) then
    Exit;
  for I := 0 to GetArrayLength(Names) - 1 do
  begin
    Key := 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\' + Names[I];
    if RegQueryStringValue(RootKey, Key, 'DisplayName', DisplayName) and
       (Pos('METATRADER 5', Uppercase(DisplayName)) > 0) and
       RegQueryStringValue(RootKey, Key, 'InstallLocation', Location) then
    begin
      Result := CheckTerminal(RemoveQuotes(Location));
      if Result <> '' then
        Exit;
    end;
  end;
end;

function ScanFolder(Base: String): String;
var
  Rec: TFindRec;
begin
  Result := '';
  if FindFirst(AddBackslash(Base) + '*', Rec) then
  try
    repeat
      if ((Rec.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0) and
         (Rec.Name <> '.') and (Rec.Name <> '..') then
      begin
        Result := CheckTerminal(AddBackslash(Base) + Rec.Name);
        if Result <> '' then
          Exit;
      end;
    until not FindNext(Rec);
  finally
    FindClose(Rec);
  end;
end;

function FindTerminal: String;
var
  Saved: String;
begin
  if RegQueryStringValue(HKCU, 'Software\{#AppId}', 'TerminalPath', Saved) and FileExists(Saved) then
  begin
    Result := Saved;
    Exit;
  end;
  Result := CheckTerminal(ExpandConstant('{commonpf64}\MetaTrader 5'));
  if Result = '' then Result := ScanUninstallKeys(HKLM64);
  if Result = '' then Result := ScanUninstallKeys(HKLM32);
  if Result = '' then Result := ScanUninstallKeys(HKCU);
  if Result = '' then Result := ScanFolder(ExpandConstant('{commonpf64}'));
  if Result = '' then Result := ScanFolder(ExpandConstant('{localappdata}\Programs'));
end;

procedure UpdateMT5Page;
begin
  if TerminalPath = '' then
    TerminalPath := FindTerminal;

  if TerminalPath <> '' then
  begin
    StatusLabel.Caption := #$2713 + '  MetaTrader 5 is installed';
    StatusLabel.Font.Color := $3A8A1F;
    DetailLabel.Caption := TerminalPath + #13#10#13#10 + 'Click Next to continue.';
    DownloadButton.Visible := False;
    RecheckButton.Visible := False;
    BrowseButton.Caption := 'Use a different one...';
  end
  else if InstallerLaunched then
  begin
    StatusLabel.Caption := 'Waiting for MetaTrader 5 to finish installing';
    StatusLabel.Font.Color := $0080D0;
    DetailLabel.Caption := 'Complete the MetaTrader 5 setup window, then click Check again.';
    DownloadButton.Caption := 'Download again';
    RecheckButton.Visible := True;
  end
  else
  begin
    StatusLabel.Caption := 'MetaTrader 5 was not found on this PC';
    StatusLabel.Font.Color := $0080D0;
    DetailLabel.Caption := '{#AppName} needs the MetaTrader 5 desktop terminal to receive live prices.' + #13#10 +
      'Setup will download the official installer from MetaQuotes (about 24 MB) and run it.';
    DownloadButton.Visible := True;
    RecheckButton.Visible := False;
  end;
end;

procedure DownloadButtonClick(Sender: TObject);
var
  ResultCode: Integer;
begin
  DownloadPage.Clear;
  DownloadPage.Add('{#MT5Url}', 'mt5setup.exe', '');
  DownloadPage.Show;
  try
    try
      DownloadPage.Download;
    except
      if not DownloadPage.AbortedByUser then
        SuppressibleMsgBox('Could not download MetaTrader 5:' + #13#10 + GetExceptionMessage,
          mbCriticalError, MB_OK, IDOK);
      Exit;
    end;
  finally
    DownloadPage.Hide;
  end;

  InstallerLaunched := True;
  UpdateMT5Page;
  { ShellExec (not Exec) so the MT5 installer can show its UAC prompt. }
  if not ShellExec('open', ExpandConstant('{tmp}\mt5setup.exe'), '', '', SW_SHOWNORMAL,
                   ewWaitUntilTerminated, ResultCode) then
    SuppressibleMsgBox('Could not start the MetaTrader 5 installer: ' + SysErrorMessage(ResultCode),
      mbCriticalError, MB_OK, IDOK);
  TerminalPath := '';
  UpdateMT5Page;
end;

procedure RecheckButtonClick(Sender: TObject);
begin
  TerminalPath := '';
  UpdateMT5Page;
end;

procedure BrowseButtonClick(Sender: TObject);
var
  FileName: String;
begin
  FileName := '';
  if GetOpenFileName('Select the MetaTrader 5 terminal (terminal64.exe)', FileName,
       ExpandConstant('{commonpf64}'), 'MetaTrader 5 terminal|terminal64.exe|Programs (*.exe)|*.exe', 'exe') then
  begin
    TerminalPath := FileName;
    UpdateMT5Page;
  end;
end;

function OnDownloadProgress(const Url, FileName: String; const Progress, ProgressMax: Int64): Boolean;
begin
  Result := True;
end;

procedure InitializeWizard;
begin
  MT5Page := CreateCustomPage(wpWelcome, 'MetaTrader 5',
    '{#AppName} streams live prices from the MetaTrader 5 desktop terminal.');

  StatusLabel := TNewStaticText.Create(MT5Page);
  StatusLabel.Parent := MT5Page.Surface;
  StatusLabel.Top := ScaleY(8);
  StatusLabel.Font.Style := [fsBold];
  StatusLabel.Font.Size := 10;

  DetailLabel := TNewStaticText.Create(MT5Page);
  DetailLabel.Parent := MT5Page.Surface;
  DetailLabel.Top := StatusLabel.Top + ScaleY(28);
  DetailLabel.Width := MT5Page.SurfaceWidth;
  DetailLabel.AutoSize := False;
  DetailLabel.WordWrap := True;
  DetailLabel.Height := ScaleY(70);

  DownloadButton := TNewButton.Create(MT5Page);
  DownloadButton.Parent := MT5Page.Surface;
  DownloadButton.Caption := 'Download and install MetaTrader 5';
  DownloadButton.Top := DetailLabel.Top + DetailLabel.Height + ScaleY(10);
  DownloadButton.Width := ScaleX(220);
  DownloadButton.Height := ScaleY(28);
  DownloadButton.OnClick := @DownloadButtonClick;

  RecheckButton := TNewButton.Create(MT5Page);
  RecheckButton.Parent := MT5Page.Surface;
  RecheckButton.Caption := 'Check again';
  RecheckButton.Top := DownloadButton.Top;
  RecheckButton.Left := DownloadButton.Left + DownloadButton.Width + ScaleX(8);
  RecheckButton.Width := ScaleX(110);
  RecheckButton.Height := DownloadButton.Height;
  RecheckButton.OnClick := @RecheckButtonClick;

  BrowseButton := TNewButton.Create(MT5Page);
  BrowseButton.Parent := MT5Page.Surface;
  BrowseButton.Caption := 'Already installed? Browse...';
  BrowseButton.Top := DownloadButton.Top + DownloadButton.Height + ScaleY(10);
  BrowseButton.Width := ScaleX(220);
  BrowseButton.Height := DownloadButton.Height;
  BrowseButton.OnClick := @BrowseButtonClick;

  DownloadPage := CreateDownloadPage('Downloading MetaTrader 5',
    'Getting the official installer from MetaQuotes...', @OnDownloadProgress);
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = MT5Page.ID then
    UpdateMT5Page;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  { Silent update: keep whatever terminal the app already uses; never stop here. }
  if (CurPageID = MT5Page.ID) and not WizardSilent then
  begin
    if (TerminalPath = '') or not FileExists(TerminalPath) then
    begin
      TerminalPath := '';
      UpdateMT5Page;
    end;
    if TerminalPath = '' then
    begin
      SuppressibleMsgBox('MetaTrader 5 is required. Download and install it, or browse to an existing terminal64.exe.',
        mbInformation, MB_OK, IDOK);
      Result := False;
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  { Close a running copy so its exe can be replaced. }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/f /im {#AppExe}', '', SW_HIDE,
       ewWaitUntilTerminated, ResultCode);
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and (TerminalPath <> '') then
    RegWriteStringValue(HKCU, 'Software\{#AppId}', 'TerminalPath', TerminalPath);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#AppId}');
    DelTree(ExpandConstant('{userappdata}\{#AppName}'), True, True, True);
  end;
end;
