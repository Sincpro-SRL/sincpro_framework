; The installer copies the new files over the old ones and deletes nothing: the modules of an older
; Python, or a screen that is gone, would stay beside the new ones. These three folders are ours
; whole, so they are emptied first. The data is in another place.

!macro NSIS_HOOK_PREINSTALL
  !insertmacro CheckIfAppIsRunning "$INSTDIR\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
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
