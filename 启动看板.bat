@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Project Board - closing this window stops the server

set "PYEXE="
where python >nul 2>&1 && set "PYEXE=python"

if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python39\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python39\python.exe"
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"

if not defined PYEXE (
  echo.
  echo   [X] Python not found.
  echo.
  echo   Please install Python, or open board.html and use Import JSON.
  echo.
  pause
  exit /b 1
)

%PYEXE% -c "import sys" >nul 2>&1
if errorlevel 1 (
  echo.
  echo   [X] Python found but cannot run. Try installing Python from python.org.
  echo.
  pause
  exit /b 1
)

%PYEXE% -u serve.py
