@echo off
echo ===================================================
echo   LAUNCHING MAX AI ASSISTANT ECOSYSTEM
echo ===================================================

echo Starting Python AI Engine (Port 8000)...
start "MAX AI Engine" cmd /k "cd /d d:\MAX\src\ai_engine && python app/main.py"

echo Starting Python Speech Engine (Port 8001)...
start "MAX Speech Engine" cmd /k "cd /d d:\MAX\src\speech && python app/main.py"

echo Starting Java 21 Gateway Engine (Port 8080)...
start "MAX Java Core Gateway" cmd /k "cd /d d:\MAX\src\backend && mvn spring-boot:run"

echo Waiting 5 seconds for backend microservices to initialize...
timeout /t 5 /nobreak > nul

echo Launching WinUI 3 Desktop App...
start "MAX WinUI 3 Desktop" cmd /k "cd /d d:\MAX\src\desktop\MAX.Desktop && dotnet run"

echo ===================================================
echo   ALL MAX SERVICES OPERATIONAL!
echo ===================================================
