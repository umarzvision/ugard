; uGard — установщик для Windows (NSIS 3, Unicode). Собирается скриптом release/build_release.py
; makensis -DVERSION=3.1.0 -DSTAGE=<папка с файлами программы> -DOUTFILE=<exe> ugard.nsi
Unicode true
ManifestDPIAware true
SetCompressor /SOLID lzma

!include "MUI2.nsh"
!include "LogicLib.nsh"

!ifndef VERSION
  !define VERSION "0.0.0"
!endif
!define APPNAME "uGard"
!define PUBLISHER "Азия-Плюс — видеостудия"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\uGard"

Name "${APPNAME} ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\uGard"
InstallDirRegKey HKCU "Software\uGard" "InstallDir"
RequestExecutionLevel user
BrandingText "uGard ${VERSION} · Азия-Плюс"
ShowInstDetails show
ShowUninstDetails show

VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=1049 "ProductName" "uGard"
VIAddVersionKey /LANG=1049 "FileDescription" "uGard — плавное замедление для Premiere Pro"
VIAddVersionKey /LANG=1049 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=1049 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=1049 "CompanyName" "${PUBLISHER}"
VIAddVersionKey /LANG=1049 "LegalCopyright" "Азия-Плюс"

!define MUI_ICON "ugard.ico"
!define MUI_UNICON "ugard.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Установка uGard ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "uGard — плавное замедление в Premiere Pro: нейросеть дорисовывает недостающие кадры из настоящих пикселей, на видеокарте.$\r$\n$\r$\nУстановщик сам поставит всё нужное: Python 3.12, библиотеки, ffmpeg и панель Premiere. Понадобится интернет, займёт 3–10 минут.$\r$\n$\r$\nЕсли uGard уже стоит, установка обновит его.$\r$\n$\r$\nЗакройте Premiere Pro перед установкой."
!define MUI_FINISHPAGE_TEXT "Откройте Premiere Pro → Окно → Расширения → uGard.$\r$\n$\r$\nВыделите клип на таймлайне и нажмите «Замедлить плавно».$\r$\n$\r$\nДальше uGard обновляется сам — кнопка «Обновления» внизу панели."

!define PS 'powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$INSTDIR\installer\setup.ps1" -AppDir "$INSTDIR" -Step'

Function CheckPremiere
  check:
    nsExec::Exec '${PS} premiere'
    Pop $0
    ${If} $0 == 2
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Premiere Pro сейчас открыт. Закройте его и нажмите «Повтор»." IDRETRY check
      Abort
    ${EndIf}
FunctionEnd

Section "uGard" SecMain
  SetOutPath "$INSTDIR"
  RMDir /r "$INSTDIR\premiere_panel"
  RMDir /r "$INSTDIR\installer"
  RMDir /r "$INSTDIR\models"
  Delete "$INSTDIR\*.py"
  File /r "${STAGE}\*.*"

  Call CheckPremiere

  DetailPrint "Шаг 1 из 5: Python 3.12…"
  nsExec::ExecToLog '${PS} python'
  Pop $0
  ${If} $0 != 0
    MessageBox MB_ICONSTOP "Не удалось установить Python 3.12. Проверьте интернет и запустите установщик ещё раз.$\r$\nИли поставьте Python 3.12 вручную с python.org."
    Abort
  ${EndIf}

  DetailPrint "Шаг 2 из 5: библиотеки и нейросеть RIFE (~120 МБ)…"
  nsExec::ExecToLog '${PS} deps'
  Pop $0
  ${If} $0 != 0
    MessageBox MB_ICONSTOP "Не удалось установить библиотеки Python. Проверьте интернет и запустите установщик ещё раз."
    Abort
  ${EndIf}

  DetailPrint "Шаг 3 из 5: ffmpeg…"
  nsExec::ExecToLog '${PS} ffmpeg'
  Pop $0
  ${If} $0 != 0
    MessageBox MB_ICONEXCLAMATION "ffmpeg не скачался. uGard установлен, но без ffmpeg работать не будет.$\r$\nЗапустите установщик ещё раз позже."
  ${EndIf}

  DetailPrint "Шаг 4 из 5: панель Premiere Pro…"
  nsExec::ExecToLog '${PS} panel'
  Pop $0
  ${If} $0 != 0
    MessageBox MB_ICONSTOP "Не удалось установить панель в Premiere Pro."
    Abort
  ${EndIf}

  DetailPrint "Шаг 5 из 5: проверка видеокарты…"
  nsExec::ExecToLog '${PS} check'
  Pop $0
  ${If} $0 == 3
    MessageBox MB_ICONEXCLAMATION "uGard не нашёл видеокарту с поддержкой Vulkan.$\r$\nОбновите драйвер видеокарты (NVIDIA / AMD / Intel) с сайта производителя — иначе uGard будет считать на процессоре, очень медленно."
  ${EndIf}

  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateDirectory "$SMPROGRAMS\uGard"
  CreateShortcut "$SMPROGRAMS\uGard\Папка uGard.lnk" "$INSTDIR"
  CreateShortcut "$SMPROGRAMS\uGard\Удалить uGard.lnk" "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\uGard" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "uGard — плавное замедление для Premiere Pro"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\installer\ugard.ico"
  WriteRegStr HKCU "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
  DetailPrint "Готово."
SectionEnd

Section "Uninstall"
  nsExec::ExecToLog 'powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$INSTDIR\installer\setup.ps1" -AppDir "$INSTDIR" -Step uninstall'
  Pop $0
  RMDir /r "$INSTDIR"
  RMDir /r "$SMPROGRAMS\uGard"
  DeleteRegKey HKCU "${UNINSTKEY}"
  DeleteRegKey HKCU "Software\uGard"
SectionEnd
