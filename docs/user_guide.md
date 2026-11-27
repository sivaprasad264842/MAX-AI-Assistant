# MAX AI Operating System — User Guide

## 1. Quick Start
1. Run `scripts/setup_env.ps1` to install Python dependencies.
2. Launch Java Gateway: `cd src/backend && mvn spring-boot:run`.
3. Launch Python AI Engine: `cd src/ai_engine && python app/main.py`.
4. Launch Speech Engine: `cd src/speech && python app/main.py`.
5. Launch WinUI 3 Desktop App: `d:\MAX\src\desktop\MAX.Desktop\bin\Release\net9.0-windows10.0.19041.0\win-x64\MAX.Desktop.exe`.

## 2. Voice Commands
Say **"Hey MAX"** followed by your request:
- *"Hey MAX, open Instagram and send Hi to Siva"*
- *"Hey MAX, compile my Spring Boot project"*
- *"Hey MAX, send latest Java project to my iPad"*
- *"Hey MAX, what's my hardware telemetry?"*

## 3. Mobile Device Pairing
- Open MAX Companion app on Android or iPad.
- Scan the QR code displayed on the MAX Desktop Dashboard.
- Devices pair automatically with mTLS end-to-end encryption.
