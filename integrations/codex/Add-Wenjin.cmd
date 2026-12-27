@echo off
setlocal DisableDelayedExpansion
set "cli="
for %%I in (codex.exe codex.cmd) do if not defined cli set "cli=%%~$PATH:I"
if not defined cli (
    echo Codex CLI was not found on PATH. See START.txt.
    goto failed
)
pushd "%~dp0" || goto failed
if not exist ".agents\plugins\marketplace.json" (
    echo Please extract the entire ZIP first.
    popd
    goto failed
)
call "%cli%" plugin marketplace add .
if errorlevel 1 (
    popd
    goto failed
)
popd
echo Restart Codex and search Plugins for wenjin.
if /i not "%~1"=="--no-pause" pause
exit /b 0

:failed
echo Could not add the local Wenjin marketplace. See START.txt.
if /i not "%~1"=="--no-pause" pause
exit /b 1
