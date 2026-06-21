@echo off
echo Killing whisper_server python processes...
for /f "tokens=2" %%a in ('tasklist /v ^| findstr /i "whisper_server"') do (
    echo   Killing PID %%a
    taskkill /PID %%a /F 2>nul
)
echo Done
pause
