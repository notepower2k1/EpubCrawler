[Setup]
AppId=EpubCrawler
AppName=EpubCrawler
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\EpubCrawler
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir=dist
OutputBaseFilename=EpubCrawler-Setup-{#AppVersion}
SetupIconFile=build\app.ico
UninstallDisplayIcon={app}\EpubCrawler.exe
Compression=lzma/fast
SolidCompression=yes
WizardStyle=modern
[Files]
Source: "dist\EpubCrawler\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{autoprograms}\EpubCrawler"; Filename: "{app}\EpubCrawler.exe"
Name: "{autodesktop}\EpubCrawler"; Filename: "{app}\EpubCrawler.exe"
[Run]
Filename: "{app}\EpubCrawler.exe"; Description: "Open EpubCrawler"; Flags: nowait postinstall skipifsilent
