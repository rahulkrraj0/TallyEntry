Unicode true
!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "FileFunc.nsh"
!include "WinVer.nsh"
!ifndef VCREDIST
  !error "Build with /DVCREDIST=<path to Microsoft's signed Visual C++ Redistributable>"
!endif

!define APP      "TallyEntry Bridge"
!define SVC      "TallyEntryBridge"
!define MGR      "TallyEntry.Bridge.Manager.exe"
!define TASKNAME "TallyEntry Bridge Manager"
!define REGKEY   "Software\TallyEntry\Bridge"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\TallyEntryBridge"

Name "${APP}"
OutFile "out\TallyEntryBridge-Setup.exe"
InstallDir "$PROGRAMFILES64\TallyEntry\Bridge"
InstallDirRegKey HKLM "${REGKEY}" "InstallDir"
RequestExecutionLevel admin
SetCompressor /SOLID lzma
SetCompressorDictSize 32
BrandingText "TallyEntry Bridge installer"

VIProductVersion "1.0.18.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "FileDescription" "${APP} installer"
VIAddVersionKey "FileVersion" "1.0.18.0"
VIAddVersionKey "CompanyName" "TallyEntry"

!define MUI_ICON "assets\app.ico"
!define MUI_UNICON "assets\app.ico"
!define MUI_ABORTWARNING

Var Cloud
Var Host
Var Port
Var Device
Var Code
Var ExistingCfg
Var KeepCfg
Var CfgGiven
Var SvcExisted
Var hCloud
Var hHost
Var hPort
Var hDevice
Var hCode
Var hKeep

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
Page custom ConfigPageCreate ConfigPageLeave
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Open TallyEntry Bridge (status and settings)"
!define MUI_FINISHPAGE_RUN_FUNCTION LaunchManager
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "TallyEntry Bridge requires 64-bit Windows."
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin8}
    MessageBox MB_ICONSTOP "TallyEntry Bridge requires Windows 8.1 or later."
    Abort
  ${EndIf}
  ${If} ${AtMostWin8}
    MessageBox MB_ICONSTOP "Windows 8.0 is not supported. Upgrade to Windows 8.1 or use Windows 10."
    Abort
  ${EndIf}
  SetRegView 64
  SetShellVarContext all
  ; Defaults (also used for silent installs)
  StrCpy $Cloud "https://api.tallyentry.com"
  StrCpy $Host "127.0.0.1"
  StrCpy $Port "9000"
  ReadEnvStr $Device COMPUTERNAME
  StrCpy $Code ""
  StrCpy $KeepCfg "0"
  StrCpy $CfgGiven "0"
  ; Optional silent-install switches: /CLOUD= /HOST= /PORT= /DEVICE= /CODE=
  ${GetParameters} $R0
  ${GetOptions} $R0 "/CLOUD=" $R1
  ${IfNot} ${Errors}
    StrCpy $Cloud $R1
    StrCpy $CfgGiven "1"
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/HOST=" $R1
  ${IfNot} ${Errors}
    StrCpy $Host $R1
    StrCpy $CfgGiven "1"
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/PORT=" $R1
  ${IfNot} ${Errors}
    StrCpy $Port $R1
    StrCpy $CfgGiven "1"
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/DEVICE=" $R1
  ${IfNot} ${Errors}
    StrCpy $Device $R1
    StrCpy $CfgGiven "1"
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/CODE=" $R1
  ${IfNot} ${Errors}
    StrCpy $Code $R1
    StrCpy $CfgGiven "1"
  ${EndIf}
  ClearErrors
FunctionEnd

Function ConfigPageCreate
  !insertmacro MUI_HEADER_TEXT "Connection settings" "Defaults are ready to use. Change them only if you need to."
  IfFileExists "$INSTDIR\appsettings.json" 0 +3
    StrCpy $ExistingCfg "1"
    Goto +2
  StrCpy $ExistingCfg "0"

  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 12u "TallyEntry cloud base URL"
  Pop $0
  ${NSD_CreateText} 0 13u 100% 12u "$Cloud"
  Pop $hCloud

  ${NSD_CreateLabel} 0 31u 60% 12u "Tally host (127.0.0.1 = Tally on this PC)"
  Pop $0
  ${NSD_CreateLabel} 65% 31u 35% 12u "Tally port"
  Pop $0
  ${NSD_CreateText} 0 44u 60% 12u "$Host"
  Pop $hHost
  ${NSD_CreateText} 65% 44u 35% 12u "$Port"
  Pop $hPort

  ${NSD_CreateLabel} 0 62u 100% 12u "Device name (shown in the TallyEntry website)"
  Pop $0
  ${NSD_CreateText} 0 75u 100% 12u "$Device"
  Pop $hDevice

  ${NSD_CreateLabel} 0 93u 100% 12u "Connection code from the website (optional - you can add it later)"
  Pop $0
  ${NSD_CreateText} 0 106u 100% 12u "$Code"
  Pop $hCode

  ${If} $ExistingCfg == "1"
    ${NSD_CreateCheckbox} 0 126u 100% 12u "Keep my existing settings (recommended when updating)"
    Pop $hKeep
    ${NSD_Check} $hKeep
  ${EndIf}
  nsDialogs::Show
FunctionEnd

Function ValidateNoBad
  ; $0 = text. Aborts the page when it contains " or \ or is not allowed.
  StrCpy $2 0
  StrLen $3 $0
  ${While} $2 < $3
    StrCpy $4 $0 1 $2
    ${If} $4 == '"'
    ${OrIf} $4 == "\"
      StrCpy $1 "bad"
      Return
    ${EndIf}
    IntOp $2 $2 + 1
  ${EndWhile}
  StrCpy $1 "ok"
FunctionEnd

Function ConfigPageLeave
  ${NSD_GetText} $hCloud $Cloud
  ${NSD_GetText} $hHost $Host
  ${NSD_GetText} $hPort $Port
  ${NSD_GetText} $hDevice $Device
  ${NSD_GetText} $hCode $Code
  ${If} $ExistingCfg == "1"
    ${NSD_GetState} $hKeep $KeepCfg
    ${If} $KeepCfg == ${BST_CHECKED}
      StrCpy $KeepCfg "1"
      ${If} $Code != ""
        MessageBox MB_ICONINFORMATION "Your existing settings are being kept, so this connection code is not applied by the installer.$\r$\n$\r$\nAfter installing, paste it in the TallyEntry Bridge app and click Save and connect."
        StrCpy $Code ""
      ${EndIf}
      Return
    ${EndIf}
  ${EndIf}
  StrCpy $KeepCfg "0"

  ; trim trailing slash from URL
  StrCpy $0 $Cloud 1 -1
  ${If} $0 == "/"
    StrCpy $Cloud $Cloud -1
  ${EndIf}
  StrCpy $0 $Cloud 8
  StrCpy $1 $Cloud 7
  ${If} $0 != "https://"
  ${AndIf} $1 != "http://"
    MessageBox MB_ICONEXCLAMATION "The cloud base URL must start with https://"
    Abort
  ${EndIf}
  ${If} $Host == ""
    MessageBox MB_ICONEXCLAMATION "Please enter the Tally host (for example 127.0.0.1)."
    Abort
  ${EndIf}
  IntOp $0 $Port + 0
  ${If} "$0" != "$Port"
  ${OrIf} $0 < 1
  ${OrIf} $0 > 65535
    MessageBox MB_ICONEXCLAMATION "The Tally port must be a number from 1 to 65535."
    Abort
  ${EndIf}
  ${If} $Device == ""
    MessageBox MB_ICONEXCLAMATION "Please enter a device name."
    Abort
  ${EndIf}
  StrCpy $0 "$Cloud$Host$Device$Code"
  Call ValidateNoBad
  ${If} $1 == "bad"
    MessageBox MB_ICONEXCLAMATION "Quotes and backslashes are not allowed in these fields."
    Abort
  ${EndIf}
FunctionEnd

Function WriteConfig
  FileOpen $9 "$INSTDIR\appsettings.json" w
  FileWrite $9 '{$\r$\n'
  FileWrite $9 '  "TallyEntryBridge": {$\r$\n'
  FileWrite $9 '    "CloudBaseUrl": "$Cloud",$\r$\n'
  FileWrite $9 '    "PairingCode": "$Code",$\r$\n'
  FileWrite $9 '    "DeviceName": "$Device",$\r$\n'
  FileWrite $9 '    "PollIntervalSeconds": 5,$\r$\n'
  FileWrite $9 '    "HeartbeatIntervalSeconds": 30,$\r$\n'
  FileWrite $9 '    "MaxBackoffSeconds": 120,$\r$\n'
  FileWrite $9 '    "AutoDiscoverCompanies": true,$\r$\n'
  FileWrite $9 '    "ApprovedEndpoints": [$\r$\n'
  FileWrite $9 '      {$\r$\n'
  FileWrite $9 '        "Host": "$Host",$\r$\n'
  FileWrite $9 '        "Port": $Port,$\r$\n'
  FileWrite $9 '        "Product": "TallyPrime 7.2"$\r$\n'
  FileWrite $9 '      }$\r$\n'
  FileWrite $9 '    ],$\r$\n'
  FileWrite $9 '    "Companies": []$\r$\n'
  FileWrite $9 '  },$\r$\n'
  FileWrite $9 '  "Logging": {$\r$\n'
  FileWrite $9 '    "LogLevel": {$\r$\n'
  FileWrite $9 '      "Default": "Information",$\r$\n'
  FileWrite $9 '      "Microsoft": "Warning"$\r$\n'
  FileWrite $9 '    }$\r$\n'
  FileWrite $9 '  }$\r$\n'
  FileWrite $9 '}$\r$\n'
  FileClose $9
FunctionEnd

Function WriteTaskXml
  FileOpen $9 "$INSTDIR\manager-task.xml" w
  FileWriteUTF16LE /BOM $9 '<?xml version="1.0" encoding="UTF-16"?>$\r$\n'
  FileWriteUTF16LE $9 '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">$\r$\n'
  FileWriteUTF16LE $9 '<RegistrationInfo><Description>Shows the TallyEntry Bridge status icon in the system tray.</Description></RegistrationInfo>$\r$\n'
  FileWriteUTF16LE $9 '<Triggers><LogonTrigger><Enabled>true</Enabled></LogonTrigger></Triggers>$\r$\n'
  FileWriteUTF16LE $9 '<Principals><Principal id="Author"><GroupId>S-1-5-32-545</GroupId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>$\r$\n'
  FileWriteUTF16LE $9 '<Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><ExecutionTimeLimit>PT0S</ExecutionTimeLimit><AllowStartOnDemand>true</AllowStartOnDemand><Enabled>true</Enabled></Settings>$\r$\n'
  FileWriteUTF16LE $9 '<Actions Context="Author"><Exec><Command>$INSTDIR\${MGR}</Command><Arguments>--tray</Arguments></Exec></Actions>$\r$\n'
  FileWriteUTF16LE $9 '</Task>$\r$\n'
  FileClose $9
FunctionEnd

Function LaunchManager
  Exec '"$INSTDIR\${MGR}"'
FunctionEnd

Section "Install"
  SetRegView 64
  SetShellVarContext all

  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File /oname=vc_redist.x64.exe "${VCREDIST}"
  DetailPrint "Installing the Microsoft Visual C++ 2015-2019 Redistributable..."
  ExecWait '"$PLUGINSDIR\vc_redist.x64.exe" /install /quiet /norestart' $0
  ${If} $0 != 0
  ${AndIf} $0 != 3010
    MessageBox MB_ICONSTOP "The Visual C++ runtime prerequisite could not be installed (code $0). Setup cannot continue."
    Abort
  ${EndIf}

  ; Stop anything that is already running so files can be replaced
  nsExec::Exec 'taskkill /F /IM ${MGR}'
  Pop $0
  nsExec::ExecToStack 'sc query ${SVC}'
  Pop $0
  Pop $1
  ${If} $0 == 0
    StrCpy $SvcExisted "1"
    DetailPrint "Stopping existing ${APP} service..."
    nsExec::ExecToLog 'net stop ${SVC}'
    Pop $0
  ${Else}
    StrCpy $SvcExisted "0"
  ${EndIf}

  SetOutPath "$INSTDIR"
  File /r "stage\*.*"

  ; Silent update (no switches): always keep the settings already on this PC
  ${If} ${Silent}
  ${AndIf} $CfgGiven == "0"
    IfFileExists "$INSTDIR\appsettings.json" 0 +2
      StrCpy $KeepCfg "1"
  ${EndIf}
  ${If} $KeepCfg == "1"
    DetailPrint "Keeping existing settings."
  ${Else}
    DetailPrint "Writing settings..."
    Call WriteConfig
  ${EndIf}

  ; Windows service: starts at boot (delayed), restarts after crashes
  ${If} $SvcExisted == "0"
    DetailPrint "Creating Windows service..."
    nsExec::ExecToLog 'sc create ${SVC} binPath= "\"$INSTDIR\TallyEntry.Bridge.Service.exe\"" start= delayed-auto obj= "NT SERVICE\${SVC}" DisplayName= "TallyEntry Bridge"'
    Pop $0
    ${If} $0 != 0
      MessageBox MB_ICONSTOP "Could not create the Windows service (sc.exe code $0)."
      Abort
    ${EndIf}
    nsExec::ExecToLog 'sc description ${SVC} "Connects TallyEntry to TallyPrime / Tally.ERP 9 over the local network."'
    Pop $0
  ${EndIf}
  nsExec::ExecToLog 'sc config ${SVC} start= delayed-auto'
  Pop $0
  nsExec::ExecToLog 'sc failure ${SVC} reset= 86400 actions= restart/5000/restart/30000/restart/60000'
  Pop $0

  ; Data folder (credentials, job store): SYSTEM, Administrators and the service only
  CreateDirectory "$APPDATA\TallyEntry\Bridge"
  nsExec::ExecToLog 'icacls "$APPDATA\TallyEntry\Bridge" /inheritance:r /grant:r "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F" "NT SERVICE\${SVC}:(OI)(CI)M"'
  Pop $0

  ; Tray/status app starts at every sign-in
  Call WriteTaskXml
  nsExec::ExecToLog 'schtasks /Create /TN "${TASKNAME}" /XML "$INSTDIR\manager-task.xml" /F'
  Pop $0
  Delete "$INSTDIR\manager-task.xml"

  CreateDirectory "$SMPROGRAMS\TallyEntry"
  CreateShortCut "$SMPROGRAMS\TallyEntry\TallyEntry Bridge.lnk" "$INSTDIR\${MGR}" "" "$INSTDIR\app.ico"
  CreateShortCut "$DESKTOP\TallyEntry Bridge.lnk" "$INSTDIR\${MGR}" "" "$INSTDIR\app.ico"

  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKLM "${REGKEY}" "InstallDir" "$INSTDIR"
  ReadRegStr $0 HKLM "${REGKEY}" "WebsiteUrl"
  ${If} $0 == ""
    WriteRegStr HKLM "${REGKEY}" "WebsiteUrl" "https://te.zotaro.xyz"
  ${EndIf}
  WriteINIStr "$SMPROGRAMS\TallyEntry\TallyEntry Website.url" "InternetShortcut" "URL" "https://te.zotaro.xyz"
  WriteRegStr HKLM "${UNINSTKEY}" "DisplayName" "${APP}"
  WriteRegStr HKLM "${UNINSTKEY}" "DisplayVersion" "1.0.18"
  WriteRegStr HKLM "${UNINSTKEY}" "Publisher" "TallyEntry"
  WriteRegStr HKLM "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\app.ico"
  WriteRegStr HKLM "${UNINSTKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKLM "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINSTKEY}" "NoRepair" 1

  ; Start the service now when it is ready to connect
  ${If} $Code != ""
  ${OrIf} $SvcExisted == "1"
    DetailPrint "Starting ${APP} service..."
    nsExec::ExecToLog 'net start ${SVC}'
    Pop $0
  ${Else}
    DetailPrint "Service not started yet: add the connection code in the TallyEntry Bridge app, then click Save and connect."
  ${EndIf}

  ; After a silent (automatic) update, bring the tray app back
  ${If} ${Silent}
    Exec '"$INSTDIR\${MGR}" --tray'
  ${EndIf}
SectionEnd

Section "Uninstall"
  SetRegView 64
  SetShellVarContext all
  nsExec::Exec 'taskkill /F /IM ${MGR}'
  Pop $0
  nsExec::ExecToLog 'net stop ${SVC}'
  Pop $0
  nsExec::ExecToLog 'sc delete ${SVC}'
  Pop $0
  nsExec::ExecToLog 'schtasks /Delete /TN "${TASKNAME}" /F'
  Pop $0
  Delete "$SMPROGRAMS\TallyEntry\TallyEntry Bridge.lnk"
  Delete "$DESKTOP\TallyEntry Bridge.lnk"
  Delete "$SMPROGRAMS\TallyEntry\TallyEntry Website.url"
  RMDir "$SMPROGRAMS\TallyEntry"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKLM "${UNINSTKEY}"
  DeleteRegKey HKLM "${REGKEY}"
  MessageBox MB_YESNO|MB_DEFBUTTON2 "Also delete the saved connection credentials and job history in $APPDATA\TallyEntry\Bridge?$\r$\n$\r$\nChoose No if you may reinstall later or have unsynced jobs." IDNO +2
    RMDir /r "$APPDATA\TallyEntry\Bridge"
SectionEnd
