@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\create_desktop_shortcut.ps1" %*
if errorlevel 1 (
  echo.
  echo 桌面快捷方式创建失败；请查看上面的提示并重试。
  pause
  exit /b 1
)
echo.
echo 完成：桌面已生成“春风”快捷方式。以后双击它即可启动并打开网页；关闭启动窗口会停止服务。
pause
endlocal
