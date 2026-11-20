@echo off
cd /d "%~dp0"
where python >nul 2>nul && (python agent.py %* & exit /b)
where py >nul 2>nul && (py -3 agent.py %* & exit /b)
echo Python was not found. Install it from python.org and tick "Add Python to PATH". 1>&2
exit /b 1
