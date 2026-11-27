Option Explicit
Dim WshShell, fso, repoDir, errDesc
Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
repoDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = repoDir

' IMPORTANT: Pass 1 (SW_SHOWNORMAL), NOT 0 (SW_HIDE)!
' pythonw.exe is a GUI-subsystem binary (no console window is created), whereas
' passing 0 sets STARTUPINFO.wShowWindow=SW_HIDE which makes Qt6 hide the main window!
On Error Resume Next
Err.Clear
WshShell.Run "pythonw -m projects.ewoodx.app.entrypoint", 1, False
If Err.Number <> 0 Then
    errDesc = Err.Description
    Err.Clear
    WshShell.Run "cmd /k ""cd /d """ & repoDir & """ && python -m projects.ewoodx.app.entrypoint""", 1, False
    If Err.Number <> 0 Then
        MsgBox "WX failed to launch." & vbCrLf & vbCrLf & "pythonw error: " & errDesc & vbCrLf & "fallback error: " & Err.Description, vbCritical, "WX - eWoodX Launcher"
    End If
End If
