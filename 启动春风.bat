@echo off
chcp 65001 >nul
title 春风·伴侣 - 关闭这个窗口会停止服务
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "APP=start_chunfeng.py"
set "BUNDLED_DIR=surfcore-extension\surfcore-chunfeng-carrier\plugins\surfcore\extensions\chunfeng-web\runtime\python"
if not exist "%BUNDLED_DIR%\python.exe" set "BUNDLED_DIR=..\surfcore-carrier\plugins\surfcore\extensions\chunfeng-web\runtime\python"
set "STAGED_DIR=%LOCALAPPDATA%\Chunfeng\runtime\python"
if exist "%BUNDLED_DIR%\python.exe" (
  if not exist "%STAGED_DIR%\python.exe" (
    if not exist "%LOCALAPPDATA%\Chunfeng\runtime" mkdir "%LOCALAPPDATA%\Chunfeng\runtime" >nul 2>nul
    robocopy "%BUNDLED_DIR%" "%STAGED_DIR%" /E /NFL /NDL /NJH /NJS /NP /R:1 /W:1 >nul
  )
)
if exist "%STAGED_DIR%\python.exe" (
  set "PYTHONPATH=%STAGED_DIR%\Lib\site-packages;%CD%;%PYTHONPATH%"
  "%STAGED_DIR%\python.exe" "%APP%" %*
  goto :done
)
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "%APP%" %*
  goto :done
)
where py >nul 2>nul
if not errorlevel 1 (
  py -3 "%APP%" %*
  goto :done
)
where python >nul 2>nul
if not errorlevel 1 (
  python "%APP%" %*
  goto :done
)
echo Python 3.11+ was not found. Install from https://www.python.org/downloads/
echo Check "Add python.exe to PATH" during install, then run this file again.
pause
exit /b 2
:done
if errorlevel 1 (
  echo.
  echo Start failed. Keep this window and send the message above to the maintainer.
  pause
)
endlocal
