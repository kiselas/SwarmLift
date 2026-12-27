@echo off
cd /d "%~dp0"
python agent.py -p owner open
if errorlevel 1 pause
