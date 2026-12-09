@echo off
rem Disinstalla Phase Aligner. I WAV esportati non vengono toccati.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1"
