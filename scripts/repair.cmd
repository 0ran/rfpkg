@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0.." || exit /b 1
if /i "%~1"=="--verify" (
    python -B -X utf8 -m scripts.verify "%~2" "%~3" "%~4"
) else if "%~1"=="" (
    python -B -X utf8 -m src.engine.repair --help
) else (
    python -B -X utf8 -m src.engine.repair "%~1"
)
set "result=%errorlevel%"
popd
if not "%result%"=="0" echo Repair failed. See the error above.
pause
exit /b %result%
