@echo off
rem Starts the TW3VoiceCommander voice program. Leave this window open while you play; close it to stop.
cd /d "%~dp0"
".venv\Scripts\python.exe" -I tools\tw3vc.py
pause
