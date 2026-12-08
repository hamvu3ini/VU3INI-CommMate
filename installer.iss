; Inno Setup 6 script - VU3INI CommMate offline setup wizard.
; Compiled by build.py with the bundled tools\innosetup\ISCC.exe:
;   ISCC /DMyAppVersion=1.0.0 /DSourceDir=... /DOutDir=... installer.iss
; The Setup.exe contains everything (Python runtime, libraries, Chromium) and
; installs without internet. Windows-style wizard with progress bar, round
; logo, Start menu and desktop shortcuts, and an uninstaller.

#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "build\dist\VU3INI-CommMate"
#endif
#ifndef OutDir
  #define OutDir "releases"
#endif
#define MyAppName "VU3INI CommMate"
#define MyAppPublisher "Sasanka Boruah (VU3INI)"
#define MyAppExeName "VU3INI-CommMate.exe"
#define MyAppContact "hamvu3ini@gmail.com"

[Setup]
AppId={{B6F3A1D2-7C44-4E0B-9E1A-5C2D8F04A7E3}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppContact={#MyAppContact}
AppSupportURL=mailto:{#MyAppContact}
VersionInfoVersion={#MyAppVersion}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoDescription={#MyAppName} Setup
VersionInfoCompany={#MyAppPublisher}
VersionInfoCopyright=Developed by Sasanka Boruah (VU3INI)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\VU3INI CommMate
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
OutputDir={#OutDir}
OutputBaseFilename=VU3INI_CommMate_Setup_v{#MyAppVersion}
SetupIconFile=app\assets\icon.ico
WizardImageFile=app\assets\wizard_large_100.bmp,app\assets\wizard_large_125.bmp,app\assets\wizard_large_150.bmp,app\assets\wizard_large_175.bmp,app\assets\wizard_large_200.bmp,app\assets\wizard_large_250.bmp
WizardSmallImageFile=app\assets\wizard_small_100.bmp,app\assets\wizard_small_125.bmp,app\assets\wizard_small_150.bmp,app\assets\wizard_small_175.bmp,app\assets\wizard_small_200.bmp,app\assets\wizard_small_250.bmp
WizardImageStretch=no
LicenseFile=app\assets\terms.txt
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
LZMANumBlockThreads=4
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
ShowLanguageDialog=no
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel2=This will install [name/ver] on your computer.%n%nCommMate sends personalised WhatsApp messages and emails, one at a time, for personal use.%n%nEverything it needs is included, so no internet connection is required to install.%n%nDeveloped by Sasanka Boruah (VU3INI).

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "Personalised WhatsApp messages and emails"
Name: "{group}\{#MyAppName} User Guide"; Filename: "{app}\_internal\assets\help\help.html"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    if MsgBox('Also delete your CommMate settings, master password, WhatsApp link, email sign-in and delivery reports?',
              mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
    begin
      DelTree(ExpandConstant('{userappdata}\VU3INI-CommMate'), True, True, True);
      DelTree(ExpandConstant('{localappdata}\VU3INI-CommMate'), True, True, True);
    end;
end;
