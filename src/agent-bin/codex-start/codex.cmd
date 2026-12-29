@echo off
rem The codex of the app's own terminals: the installed Codex, and without its background server where that cannot start.
rem See main\core\codex_start.py.
setlocal
for %%I in ("%~dp0..\..\..") do set "MCU_FLASHER_ROOT=%%~fI"
"%MCU_FLASHER_ROOT%\src\_python\python.exe" -I -B -X utf8 "%MCU_FLASHER_ROOT%\main\core\codex_start.py" %*
