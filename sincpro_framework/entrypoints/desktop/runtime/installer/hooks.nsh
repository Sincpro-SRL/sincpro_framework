; What is asked and done around the installer Tauri makes for Windows.

; The program is `backend`, `web` and `programs`, and it is deleted whole: before the next version is
; copied, and when it is uninstalled. Without this the installer writes over what was there, and the
; uninstaller deletes the files it knows, so the modules of an older Python would stay beside the new
; ones. The data is in another folder.

!macro DeleteTheProgram
  ; The backend ends after its window, and Windows deletes no file of a program that runs.
  StrCpy $R9 0
  ${Do}
    RMDir /r "$INSTDIR\backend"
    ${IfNot} ${FileExists} "$INSTDIR\backend\*.*"
      ${Break}
    ${EndIf}
    Sleep 500
    IntOp $R9 $R9 + 1
  ${LoopUntil} $R9 >= 30
  RMDir /r "$INSTDIR\web"
  RMDir /r "$INSTDIR\programs"
!macroend

; Nothing stops a person from opening the program while it is copied, and what is there is half of it.
; This file is held meanwhile, and the window waits until it is let go. It says then that the program
; is whole; after a cut it says nothing, and the window offers to install it again.

Var BeingInstalled

; A person who does not let their open program be closed ends the installation first, with nothing
; touched. What was there is deleted only where this program is installed: a person may choose any
; folder for it, and one with those names may be theirs.

!macro NSIS_HOOK_PREINSTALL
  !insertmacro CheckIfAppIsRunning "$INSTDIR\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
  FileOpen $BeingInstalled "$INSTDIR\being_installed" w
  ${If} ${FileExists} "$INSTDIR\${MAINBINARYNAME}.exe"
  ${OrIf} ${FileExists} "$INSTDIR\uninstall.exe"
    !insertmacro DeleteTheProgram
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTINSTALL
  FileWrite $BeingInstalled "whole"
  FileClose $BeingInstalled
  Delete "$INSTDIR\being_installed"
!macroend

; The uninstaller has a box that deletes what the person saved, one click away from years of work, and
; the copies are there too. So it is asked again, and who only presses Enter loses nothing.

!macro NSIS_HOOK_PREUNINSTALL
  ${If} $DeleteAppDataCheckboxState = 1
  ${AndIf} $UpdateMode <> 1
    StrCpy $R9 "Everything you saved with ${PRODUCTNAME}, and every copy of it, will be deleted forever. Delete it?"
    ${If} $LANGUAGE = ${LANG_SPANISH}
      StrCpy $R9 "Todo lo que guardaste con ${PRODUCTNAME}, y todas sus copias, se va a borrar para siempre. ${U+00BF}Borrarlo?"
    ${EndIf}
    MessageBox MB_YESNO|MB_ICONEXCLAMATION|MB_DEFBUTTON2 "$R9" /SD IDYES IDYES deletes_the_data
      StrCpy $DeleteAppDataCheckboxState 0
    deletes_the_data:
  ${EndIf}
  !insertmacro CheckIfAppIsRunning "$INSTDIR\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
  !insertmacro DeleteTheProgram
  Delete "$INSTDIR\being_installed"
!macroend
