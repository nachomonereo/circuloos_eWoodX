@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "REPO=%~dp0"
if "%REPO:~-1%"=="\" set "REPO=%REPO:~0,-1%"
set "ICON=%REPO%\projects\ewoodx\app\assets\wx_icon.ico"
set "VBS=%REPO%\launch_wx.vbs"
set "WSCRIPT=%SystemRoot%\System32\wscript.exe"

powershell -NoProfile -Command "$q = [char]34; $ws = New-Object -ComObject WScript.Shell; $desk = [Environment]::GetFolderPath('Desktop'); $sc = $ws.CreateShortcut($desk + '\WX.lnk'); $sc.TargetPath = '%WSCRIPT%'; $sc.Arguments = '//nologo ' + $q + '%VBS%' + $q; $sc.WorkingDirectory = '%REPO%'; $sc.IconLocation = '%ICON%,0'; $sc.Description = 'WX - eWoodX Native Offline Desktop Application'; $sc.Save(); Write-Host ('Shortcut created: ' + $desk + '\WX.lnk')"
echo Done. Double-click WX on your Desktop to launch the native app.
