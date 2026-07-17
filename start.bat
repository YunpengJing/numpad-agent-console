@echo off
REM Start the agent keyboard manually (daemon auto-launches the hotkey layer).
REM Normally you don't need this - the Claude Code hook auto-starts it on first use.
cd /d "%~dp0"
echo Starting agent keyboard daemon...
start "agent-keyboard daemon" python "%~dp0daemon.py"
echo.
echo  Running. Turn NumLock OFF to use the numpad as the agent console.
echo  Close the "agent-keyboard daemon" window to stop and restore the lights.
echo.
