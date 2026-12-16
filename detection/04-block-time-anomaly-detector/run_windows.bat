@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
title ChainPulse 블록 생성 감시

where py >nul 2>nul
if errorlevel 1 (
  echo Python이 설치되어 있지 않습니다.
  echo https://www.python.org/downloads/windows/ 에서 Python 3.11 이상을 설치하세요.
  echo 설치 화면에서 "Add Python to PATH"를 체크하세요.
  pause
  exit /b 1
)

py -3 -c "import sys; assert sys.version_info >= (3,10)" >nul 2>nul
if errorlevel 1 (
  echo Python 3.10 이상이 필요합니다.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo 처음 실행: 필요한 환경을 준비합니다...
  py -3 -m venv .venv
  if errorlevel 1 goto failed
)

echo 필요한 프로그램 구성요소를 확인합니다...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed

echo ChainPulse를 실행합니다...
".venv\Scripts\python.exe" windows_app.py
if errorlevel 1 goto failed
exit /b 0

:failed
echo.
echo 실행 중 문제가 발생했습니다. 위 오류 내용을 확인해 주세요.
pause
exit /b 1
