@echo off
REM Run CommMate straight from app\ (after one build has installed the libraries).
cd /d "%~dp0app"
"..\tools\python\python.exe" main.py
