@echo off
rem Presses MCU Flasher's Clean, Compile or Upload button for the sketch it has open: main\core\ai_buttons.py.
setlocal
for %%I in ("%~dp0..\..") do set "MCU_FLASHER_ROOT=%%~fI"
"%MCU_FLASHER_ROOT%\src\_python\python.exe" -I -B -X utf8 "%MCU_FLASHER_ROOT%\main\core\ai_buttons.py" %*
