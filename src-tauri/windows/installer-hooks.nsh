; Keep language selection available when an older install saved English.
!define MUI_LANGDLL_ALWAYSSHOW
!define MUI_LANGDLL_ALLLANGUAGES

!macro SAG_STOP_INSTALLED_COMPONENTS
  !insertmacro CheckIfAppIsRunning "$INSTDIR\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
  ${If} ${FileExists} "$INSTDIR\bin\sag.exe"
    nsExec::ExecToLog /TIMEOUT=15000 '"$INSTDIR\bin\sag.exe" service stop'
    Pop $0
    ${If} $0 != 0
      DetailPrint "SAG service stop returned $0; checking the installed sag.exe for running processes."
    ${EndIf}
    !insertmacro CheckIfAppIsRunning "$INSTDIR\bin\sag.exe" "${PRODUCTNAME} (sag.exe)"
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro SAG_STOP_INSTALLED_COMPONENTS
  !ifdef SAG_PINNED_BGE_RUNTIME
    ; Never overlay NumPy wheels: removed/renamed native files from an older
    ; version must not survive in the new interpreter's site-packages.
    ${If} ${FileExists} "$INSTDIR\local-model\python\python.exe"
      ${If} ${FileExists} "$INSTDIR\local-model\python.before-upgrade\python.exe"
        RMDir /r "$INSTDIR\local-model\python.before-upgrade"
      ${EndIf}
      ClearErrors
      Rename "$INSTDIR\local-model\python" "$INSTDIR\local-model\python.before-upgrade"
      ${If} ${Errors}
        MessageBox MB_ICONSTOP|MB_OK "Cannot replace the BGE runtime. Close SAG Wiki and its diagnostic tools, then retry installation."
        Abort
      ${EndIf}
    ${EndIf}
  !endif
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro SAG_STOP_INSTALLED_COMPONENTS
!macroend

; Update only existing shortcuts that point to this installation. Keep their
; target, arguments, working directory and AppUserModelID intact.
!macro SAG_UPDATE_SHORTCUT_ICON shortcut
  Push $0
  Push $1
  Push $2
  Push $3
  !insertmacro IsShortcutTarget "${shortcut}" "$INSTDIR\${MAINBINARYNAME}.exe"
  Pop $0
  ${If} $0 = 1
    !insertmacro ComHlpr_CreateInProcInstance ${CLSID_ShellLink} ${IID_IShellLink} r0 ""
    ${If} $0 P<> 0
      ${IUnknown::QueryInterface} $0 '("${IID_IPersistFile}",.r1)'
      ${If} $1 P<> 0
        ${IPersistFile::Load} $1 '("${shortcut}", ${STGM_READWRITE})i.r2'
        ${If} $2 >= 0
          ${IShellLink::SetIconLocation} $0 '(w "$INSTDIR\icons\sag-rounded-v2.ico", i 0)i.r2'
        ${EndIf}
        ${If} $2 >= 0
          ${IPersistFile::Save} $1 '("${shortcut}",1)i.r2'
        ${EndIf}
        ${IUnknown::Release} $1 ""
      ${Else}
        StrCpy $2 -1
      ${EndIf}
      ${IUnknown::Release} $0 ""
    ${Else}
      StrCpy $2 -1
    ${EndIf}
    ${If} $2 >= 0
      ; SHCNE_UPDATEITEM / SHCNF_PATHW refreshes this shortcut only.
      System::Call 'shell32::SHChangeNotify(i 0x2000, i 0x5, w "${shortcut}", p 0) v'
    ${Else}
      DetailPrint "Could not update shortcut icon: ${shortcut} (HRESULT $2)"
    ${EndIf}
  ${EndIf}
  Pop $3
  Pop $2
  Pop $1
  Pop $0
!macroend

!macro NSIS_HOOK_POSTINSTALL
  !ifdef SAG_PINNED_BGE_RUNTIME
    ${If} ${FileExists} "$INSTDIR\dependencies\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
      Push $0
      Push $1
      ReadRegStr $0 HKLM "SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" "pv"
      ${If} $0 == ""
        ReadRegStr $0 HKLM "SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" "pv"
      ${EndIf}
      ${If} $0 == ""
        ReadRegStr $0 HKCU "SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" "pv"
      ${EndIf}
      ${If} $0 == ""
      ${OrIf} $0 == "0.0.0.0"
        DetailPrint "Installing WebView2 from the bundled offline installer..."
        StrCpy $1 -1
        ClearErrors
        ExecWait '"$INSTDIR\dependencies\MicrosoftEdgeWebView2RuntimeInstallerX64.exe" /silent /install' $1
        ${If} ${Errors}
          StrCpy $1 -1
        ${EndIf}
        ${If} $1 == 3010
          SetRebootFlag true
        ${ElseIf} $1 != 0
          MessageBox MB_ICONEXCLAMATION|MB_OK "WebView2 offline installation returned $1. Its installer is retained in the dependencies folder for retry."
        ${EndIf}
      ${Else}
        DetailPrint "An installed WebView2 runtime was found ($0)."
      ${EndIf}
      Pop $1
      Pop $0
    ${EndIf}
    ${If} ${FileExists} "$INSTDIR\local-model\python\python.exe"
      RMDir /r "$INSTDIR\local-model\python.before-upgrade"
    ${EndIf}
  !endif
  ; Large OCR payloads travel beside Setup.exe to stay within NSIS's 2 GiB
  ; executable limit. The application verifies hashes and probes before activation.
  ${If} ${FileExists} "$EXEDIR\components\docling-documents\manifest.json"
    CreateDirectory "$INSTDIR\components"
    ClearErrors
    DetailPrint "Preparing the offline document recognition component..."
    CopyFiles /SILENT "$EXEDIR\components\docling-documents" "$INSTDIR\components" 1900000
    ${If} ${Errors}
      DetailPrint "Could not copy the OCR companion. Import components\docling-documents from the installation media in File settings."
      ClearErrors
    ${EndIf}
  ${EndIf}
  !insertmacro SAG_UPDATE_SHORTCUT_ICON "$DESKTOP\${PRODUCTNAME}.lnk"
  !insertmacro SAG_UPDATE_SHORTCUT_ICON "$SMPROGRAMS\${PRODUCTNAME}.lnk"
!macroend
