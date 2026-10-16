@echo off
rem Только показать план разбора, ничего не перенося.
for %%f in ("%~dp0*.ps1") do set "PS1=%%~f"
if "%~1"=="" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Plan
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Plan -Folder "%~1"
)
