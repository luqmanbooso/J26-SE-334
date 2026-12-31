' Silent zero-console launcher for HEART Studio Pro
Option Explicit

Dim fso, shell, appDir, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

appDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = appDir

cmd = "pythonw.exe """ & appDir & "\heart_desktop_app.py"""
shell.Run cmd, 0, False
