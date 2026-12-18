; GM's Screen installer (NSIS 3). Build with build_installer.py, which stages the files and passes:
;   VERSION, VERSION4 (x.x.x.x), STAGE (staged install folder), OUTFILE, ICON, REMOVE_LIST, [AMD64]
;
; Per-user install, no admin rights: %LOCALAPPDATA%\Programs\GMScreen, Start Menu + optional desktop
; shortcut, Apps & Features entry, in-place upgrades. Optional: Blender add-on, Painter plugin and Unreal menus, done by
; the bundled Python (app\gmscreen\core\integrations.py), which the uninstaller also uses to remove them.

!ifdef AMD64
  Target amd64-unicode
!else
  Unicode true
!endif
SetCompressor /SOLID lzma
SetCompressorDictSize 64
RequestExecutionLevel user
ManifestDPIAware true

!define APPNAME "GM's Screen"
!define APPID "GMScreen"
!define PUBLISHER "Team6"
!define EXE "GMScreen.exe"
!define REGKEY "Software\${APPID}"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}"

Name "${APPNAME}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\${APPID}"
InstallDirRegKey HKCU "${REGKEY}" "InstallDir"
BrandingText "${APPNAME} ${VERSION}"
ShowInstDetails show
ShowUninstDetails show

VIProductVersion "${VERSION4}"
VIAddVersionKey "ProductName" "${APPNAME}"
VIAddVersionKey "CompanyName" "${PUBLISHER}"
VIAddVersionKey "FileDescription" "${APPNAME} Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "${PUBLISHER}"

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "Sections.nsh"
!include "${REMOVE_LIST}"

!define MUI_ICON "${ICON}"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${__FILEDIR__}\welcome.bmp"
!define MUI_UNICON "${ICON}"
!define MUI_ABORTWARNING
!define MUI_COMPONENTSPAGE_SMALLDESC
!define MUI_WELCOMEPAGE_TITLE "${APPNAME} ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "This installs ${APPNAME}, the game art pipeline: folder structure, round trip between Blender, Substance 3D Painter and Unreal Engine 5, publishing and a tracker.$\r$\n$\r$\nIt brings its own Python and Qt, so nothing else is needed. It installs for your Windows user only and needs no administrator rights. If ${APPNAME} is already installed, it is updated in place and your settings and projects are kept.$\r$\n$\r$\nClose ${APPNAME}, Blender and Substance 3D Painter before you continue."
!define MUI_FINISHPAGE_NOAUTOCLOSE      ; keep the log visible: it says what happened with Blender / Painter
!define MUI_UNFINISHPAGE_NOAUTOCLOSE
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "Start ${APPNAME}"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipDirectoryOnUpgrade
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"

; ---------------------------------------------------------------------------
; A running GM's Screen (or its bundled Python) keeps python313.dll / GMScreen.exe open for writing.
; ---------------------------------------------------------------------------
!macro CHECK_NOT_RUNNING_FN prefix
Function ${prefix}CheckNotRunning
  retry:
  ${If} ${FileExists} "$INSTDIR\${EXE}"
    ClearErrors
    FileOpen $0 "$INSTDIR\${EXE}" a
    ${IfNot} ${Errors}
      FileClose $0
      FileOpen $0 "$INSTDIR\python313.dll" a
    ${EndIf}
    ${If} ${Errors}
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "${APPNAME} is running.$\r$\n$\r$\nClose it, then press Retry." /SD IDCANCEL IDRETRY retry
      Abort "${APPNAME} is running. Close it and run this again."
    ${EndIf}
    FileClose $0
  ${EndIf}
FunctionEnd
!macroend
!insertmacro CHECK_NOT_RUNNING_FN ""
!insertmacro CHECK_NOT_RUNNING_FN "un."


Function SkipDirectoryOnUpgrade
  ReadRegStr $0 HKCU "${REGKEY}" "InstallDir"
  ${If} $0 != ""
  ${AndIf} ${FileExists} "$0\${EXE}"
    Abort   ; already installed: update in place
  ${EndIf}
FunctionEnd

; ---------------------------------------------------------------------------
Section "${APPNAME}" SecApp
  SectionIn RO
  Call CheckNotRunning
  ${If} ${FileExists} "$INSTDIR\${EXE}"
    DetailPrint "Updating the existing installation in $INSTDIR"
    SetDetailsPrint textonly
    !insertmacro REMOVE_INSTALLED_FILES   ; old runtime + app, so no stale files stay behind
    SetDetailsPrint both
  ${EndIf}
  SetOutPath "$INSTDIR"
  DetailPrint "Copying ${APPNAME} and its Python / Qt runtime..."
  SetDetailsPrint textonly
  File /r "${STAGE}\*"
  SetDetailsPrint both
  WriteUninstaller "$INSTDIR\Uninstall.exe"

  WriteRegStr HKCU "${REGKEY}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${REGKEY}" "Version" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "${APPNAME}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\${EXE},0"
  WriteRegStr HKCU "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINSTKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
  SetDetailsPrint none
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  SetDetailsPrint both
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKCU "${UNINSTKEY}" "EstimatedSize" $0

  CreateShortcut "$SMPROGRAMS\${APPNAME}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\${EXE}" 0 SW_SHOWNORMAL "" "${APPNAME}"
SectionEnd

Section "Desktop shortcut" SecDesktop
  CreateShortcut "$DESKTOP\${APPNAME}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\${EXE}" 0 SW_SHOWNORMAL "" "${APPNAME}"
  WriteRegDWORD HKCU "${REGKEY}" "DesktopShortcut" 1
SectionEnd

Section "Blender add-on (Game Art Setup)" SecBlender
  DetailPrint "Blender add-ons:"
  nsExec::ExecToLog '"$INSTDIR\python.exe" -u -m gmscreen.core.integrations install --blender'
  Pop $0
  ${If} $0 != 0
    DetailPrint "Blender add-ons: finished with warnings (see above)."
  ${EndIf}
SectionEnd

Section "Substance 3D Painter plugin" SecPainter
  DetailPrint "Painter plugin:"
  nsExec::ExecToLog '"$INSTDIR\python.exe" -u -m gmscreen.core.integrations install --painter'
  Pop $0
  ${If} $0 != 0
    DetailPrint "Painter plugin: finished with warnings (see above)."
  ${EndIf}
SectionEnd

Section "Unreal Editor menus (Edit in Blender / Substance)" SecUnreal
  DetailPrint "Unreal Editor menus:"
  nsExec::ExecToLog '"$INSTDIR\python.exe" -u -m gmscreen.core.integrations install --unreal'
  Pop $0
  ${If} $0 != 0
    DetailPrint "Unreal Editor menus: finished with warnings (see above)."
  ${EndIf}
SectionEnd

Section "Connect to Claude (Claude Desktop / Claude Code)" SecClaude
  DetailPrint "Claude:"
  nsExec::ExecToLog '"$INSTDIR\python.exe" -u -m gmscreen.core.integrations install --claude'
  Pop $0
  ${If} $0 != 0
    DetailPrint "Claude: finished with warnings (see above)."
  ${EndIf}
SectionEnd

Section "-Finish"
  ${IfNot} ${SectionIsSelected} ${SecDesktop}
    Delete "$DESKTOP\${APPNAME}.lnk"
    WriteRegDWORD HKCU "${REGKEY}" "DesktopShortcut" 0
  ${EndIf}
SectionEnd

Function .onInit
  ; keep the desktop-shortcut choice from the last install
  ClearErrors
  ReadRegDWORD $0 HKCU "${REGKEY}" "DesktopShortcut"
  ${IfNot} ${Errors}
  ${AndIf} $0 == 0
    !insertmacro UnselectSection ${SecDesktop}
  ${EndIf}
FunctionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecApp} "${APPNAME} with its own Python 3.13 and Qt runtime. Start Menu shortcut and an entry in Apps & Features."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} "A ${APPNAME} shortcut on the desktop."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecBlender} "Copies the Game Art Setup add-on into every Blender 5.3 or newer on this PC and switches it on (Blender must be closed)."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecPainter} "Copies the pipeline plugin to Documents\Adobe\Adobe Substance 3D Painter\python\startup, and the shared gms_core module to ...\python\modules."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecUnreal} "For your Windows user, all Unreal projects: Edit in Blender, Edit in Substance, Edit Level in Blender and Sync Blender Asset Library menus (Documents\UnrealEngine\Python). Each project still needs Settings > Project > Set up Unreal project."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecClaude} "Adds the GM's Screen tools to Claude Desktop and Claude Code for your Windows user, so you can ask Claude in any chat to work in your GM's Screen projects. Restart Claude Desktop afterwards."
!insertmacro MUI_FUNCTION_DESCRIPTION_END

; ---------------------------------------------------------------------------
Section "Uninstall"
  Call un.CheckNotRunning
  ${If} ${FileExists} "$INSTDIR\python.exe"
    DetailPrint "Removing the Blender add-ons and Painter plugin that ${APPNAME} installed:"
    nsExec::ExecToLog '"$INSTDIR\python.exe" -u -m gmscreen.core.integrations uninstall'
    Pop $0
  ${EndIf}
  Delete "$SMPROGRAMS\${APPNAME}.lnk"
  Delete "$DESKTOP\${APPNAME}.lnk"
  DetailPrint "Removing $INSTDIR"
  SetDetailsPrint textonly
  !insertmacro REMOVE_INSTALLED_FILES
  SetDetailsPrint both
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINSTKEY}"
  DeleteRegKey HKCU "${REGKEY}"
  DetailPrint "Settings in %APPDATA%\GMScreen and your projects were kept."
SectionEnd
