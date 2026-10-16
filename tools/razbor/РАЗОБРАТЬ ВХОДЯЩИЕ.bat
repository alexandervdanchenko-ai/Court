@echo off
rem Разбор папок "_ВХОДЯЩИЕ" всех дел (или одной папки дела, перетащенной на этот файл).
for %%f in ("%~dp0*.ps1") do set "PS1=%%~f"
if "%~1"=="" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Folder "%~1"
)
