@echo off
cd /d "%~dp0"
python estamp_app.py
if errorlevel 1 pause
