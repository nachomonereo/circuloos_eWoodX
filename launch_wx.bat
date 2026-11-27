@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting WX - eWoodX Native Desktop Application (Offline)...
python -m projects.ewoodx.app.entrypoint %*
if errorlevel 1 (
    echo.
    echo [WX] Application exited with error code %errorlevel%.
    pause
)
