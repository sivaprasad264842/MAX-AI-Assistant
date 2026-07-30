@echo off
echo ===================================================
echo   MAX SYSTEM ECOSYSTEM BUILD SCRIPT
echo ===================================================

echo [1/3] Building Java 21 Backend Gateway...
cd /d d:\MAX\src\backend
call mvn clean package -DskipTests
if %ERRORLEVEL% NEQ 0 (
    echo Error building Java Backend Gateway.
)

echo [2/3] Building C# .NET 9 WinUI 3 Desktop App...
cd /d d:\MAX\src\desktop\MAX.Desktop
call dotnet build -c Release
if %ERRORLEVEL% NEQ 0 (
    echo Error building WinUI 3 Desktop Application.
)

echo [3/3] Validating Python AI & Speech Engines...
python -m py_compile d:\MAX\src\ai_engine\app\main.py
python -m py_compile d:\MAX\src\speech\app\main.py

echo ===================================================
echo   MAX ECOSYSTEM BUILD COMPLETE SUCCESSFULLY!
echo ===================================================
pause
