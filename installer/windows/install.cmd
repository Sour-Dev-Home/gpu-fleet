@echo off
rem Fleet contributor installer (ADR 0044). Put your .fleetinvite file next to this file (or drag it onto it)
rem and double-click. Windows PowerShell 5.1 runs install.ps1 with the execution policy relaxed for this one
rem process. PSModulePath is cleared so a pwsh 7 window's module folders cannot break 5.1's cmdlets.
set "PSModulePath="
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
