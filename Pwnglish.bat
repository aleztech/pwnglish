@echo off
rem Windows: double-click to start. The first time it installs everything it needs.
cd /d "%~dp0"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul
if errorlevel 1 (
  echo Installing uv, which manages Python for Pwnglish
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
)
uv run --no-dev python -m coach
if errorlevel 1 pause
