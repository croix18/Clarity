; Clarity per-user installer. Built by build_windows.sh with makensis.
Unicode true
Target amd64-unicode
!include "MUI2.nsh"

Name "Clarity"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\Clarity"
InstallDirRegKey HKCU "Software\Clarity" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
BrandingText " "

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\Clarity.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Open Clarity"

!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Clarity"
VIAddVersionKey "FileDescription" "Clarity installer"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" " "

!define UNINST "Software\Microsoft\Windows\CurrentVersion\Uninstall\Clarity"

Section "Clarity" SecMain
  SectionIn RO
  ; Replace an earlier version's program files; settings and history live elsewhere and stay.
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\bin"
  RMDir /r "$INSTDIR\licenses"
  SetOutPath "$INSTDIR"
  File /r "${SRCDIR}\*.*"
  WriteUninstaller "$INSTDIR\Uninstall Clarity.exe"
  CreateShortcut "$SMPROGRAMS\Clarity.lnk" "$INSTDIR\Clarity.exe"
  WriteRegStr HKCU "Software\Clarity" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINST}" "DisplayName" "Clarity"
  WriteRegStr HKCU "${UNINST}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST}" "DisplayIcon" "$INSTDIR\Clarity.exe"
  WriteRegStr HKCU "${UNINST}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINST}" "UninstallString" '"$INSTDIR\Uninstall Clarity.exe"'
  WriteRegDWORD HKCU "${UNINST}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST}" "NoRepair" 1
SectionEnd

Section /o "Desktop shortcut" SecDesktop
  CreateShortcut "$DESKTOP\Clarity.lnk" "$INSTDIR\Clarity.exe"
SectionEnd

LangString DESC_Main ${LANG_ENGLISH} "The Clarity app, with FFmpeg and ExifTool."
LangString DESC_Desktop ${LANG_ENGLISH} "Put a Clarity shortcut on the desktop."
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecMain} $(DESC_Main)
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} $(DESC_Desktop)
!insertmacro MUI_FUNCTION_DESCRIPTION_END

; Removes only Clarity's own program files. Your videos, the Holding and Quarantine folders,
; and Clarity's settings and history are left alone.
Section "Uninstall"
  Delete "$SMPROGRAMS\Clarity.lnk"
  Delete "$DESKTOP\Clarity.lnk"
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\bin"
  RMDir /r "$INSTDIR\licenses"
  Delete "$INSTDIR\Clarity.exe"
  Delete "$INSTDIR\Read me.txt"
  Delete "$INSTDIR\Uninstall Clarity.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINST}"
  DeleteRegKey HKCU "Software\Clarity"
SectionEnd
