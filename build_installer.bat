@echo off
REM ==========================================================================
REM  VU3INI CommMate - offline one-click build
REM  Developed by Sasanka Boruah (VU3INI)
REM
REM  Needs NOTHING installed and NO internet. This kit already contains:
REM    tools\python      Python 3.12 (64-bit, portable)
REM    wheels\           every library (PySide6, Playwright, PyInstaller ...)
REM    browser\chromium  portable Chromium for WhatsApp Web
REM    tools\innosetup   Inno Setup compiler for the setup wizard
REM
REM  Output (the version number rises by one after every successful build):
REM    releases\v1.0.0\VU3INI_CommMate_Setup_v1.0.0.exe
REM    releases\v1.0.0\VU3INI_CommMate_Portable_v1.0.0.zip
REM
REM  Choose a version yourself:  build_installer.bat --version 2.0.0
REM ==========================================================================
setlocal EnableExtensions
cd /d "%~dp0"
if not exist "tools\python\python.exe" (
    echo.
    echo This folder has no tools\python, wheels or browser folders.
    echo.
    echo If this is the SOURCE package ^(VU3INI_CommMate_Source_v...zip, about 3 MB^):
    echo   it is meant for GitHub and the macOS build only. To build for Windows use
    echo   the full offline build kit ^(VU3INI_CommMate_OfflineBuildKit_v...zip, ~360 MB^).
    echo.
    echo If this is the full kit: it was not fully extracted. Extract the whole ZIP
    echo   to a folder such as C:\CMKit and try again.
    goto :fail
)
"tools\python\python.exe" -I build.py %*
if errorlevel 1 goto :fail
echo.
echo Opening the releases folder ...
start "" "%~dp0releases"
endlocal
pause
exit /b 0
:fail
echo.
echo *** BUILD FAILED - see the messages above (also saved in build\build_log.txt). ***
endlocal
pause
exit /b 1
