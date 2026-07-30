# MAX — Real-Time Cross-Platform AI Assistant Ecosystem (JARVIS Inspired)

MAX is a local-first, production-grade AI assistant operating system featuring natural voice interaction, offline speech processing, long-term hybrid memory, dynamic model routing, and OS-level automation across Windows, Android, and iPad.

---

## 📋 System Prerequisites

Before running MAX, ensure your Windows host machine has the following tools installed:

1. **Python 3.10+** (with `pip`)
   - Download: [python.org](https://www.python.org/downloads/)
2. **Java 21 JDK** & **Apache Maven**
   - Download JDK 21: [Eclipse Temurin](https://adoptium.net/) or [Oracle JDK 21](https://www.oracle.com/java/technologies/downloads/#java21)
   - Download Maven: [maven.apache.org](https://maven.apache.org/download.cgi)
3. **.NET 9 SDK** (for WinUI 3 Desktop App)
   - Download: [dotnet.microsoft.com](https://dotnet.microsoft.com/download/dotnet/9.0)
4. *(Optional)* **NVIDIA CUDA Toolkit** or **DirectML** for GPU acceleration.

---

## 🚀 Quick Start (Running Everything in 1-Click)

### Option 1: Automated Script Setup & Run

Open PowerShell as Administrator in `d:\MAX`:

```powershell
# 1. Install all dependencies and check environment
.\scripts\setup_env.ps1

# 2. Build and launch all MAX services
.\scripts\run_all.bat
```

---

## 🛠️ Step-by-Step Manual Build & Execution

If you prefer launching each service individually, follow these steps:

### Step 1: Install Python AI & Speech Engine Dependencies

```bash
# Navigate to workspace root
cd d:\MAX

# Install AI Engine dependencies
pip install -r src/ai_engine/requirements.txt

# Install Speech Engine dependencies
pip install -r src/speech/requirements.txt
```

### Step 2: Start the Python Local AI Engine (Port 8000)

```bash
cd d:\MAX\src\ai_engine
python app/main.py
```
*The AI Engine is now running at `http://localhost:8000` with model routing (Fast, Reasoning, Coder, Vision).*

### Step 3: Start the Offline Speech Engine (Port 8001)

Open a new terminal window:

```bash
cd d:\MAX\src\speech
python app/main.py
```
*The Speech Engine is now running at `http://localhost:8001` (Whisper STT & Piper TTS).*

### Step 4: Build & Launch Java 21 Core Gateway Engine (Port 8080)

Open a new terminal window:

```bash
cd d:\MAX\src\backend
mvn clean spring-boot:run
```
*The Java Core Gateway is now active at `http://localhost:8080` managing memory entities, device sync matrix, and command parsing.*

### Step 5: Launch the Windows WinUI 3 Desktop Application

Open a new terminal window:

```bash
cd d:\MAX\src\desktop\MAX.Desktop
dotnet run
```
*The futuristic Iron Man HUD Desktop Dashboard will open with live waveform visualization, system telemetry, and voice command controls.*

---

## 📱 Mobile Companion App Setup

### Android Companion (`src/mobile_android`)
1. Open `src/mobile_android` in **Android Studio**.
2. Build and install the APK on your Android phone/tablet.
3. Open Android **Settings** -> **Accessibility** -> Enable **MAX Companion Automation Service**.
4. Launch the app and pair via local network or QR code.

### iPad Companion (`src/mobile_ios`)
1. Open `src/mobile_ios` in **Xcode** on macOS.
2. Select your iPad target and click **Run**.
3. Allow Local Network permissions for encrypted local sync.

---

## 🎙️ Sample Voice Commands

Say **"Hey MAX"** or type into the WinUI 3 prompt bar:

- *"Hey MAX, open Instagram and send Hi to Siva"*
- *"Hey MAX, compile my Spring Boot project"*
- *"Hey MAX, send latest Java project to my iPad"*
- *"Hey MAX, what's my hardware telemetry?"*
- *"Hey MAX, turn off Bluetooth and adjust volume"*

---

## 📂 Project Architecture

```
d:\MAX\
├── proto/             # Protocol Buffer Low-Latency gRPC Schemas
├── src/
│   ├── desktop/       # C# .NET 9 WinUI 3 Desktop HUD App
│   ├── backend/       # Java 21 Spring Boot Orchestration Gateway
│   ├── ai_engine/     # Python FastAPI Local LLM & Intent Router
│   ├── speech/        # Offline Faster-Whisper STT & Piper TTS Engine
│   ├── automation/    # Windows Win32/UIAutomation & Browser Driver
│   ├── mobile_android/# Android Jetpack Compose App & Accessibility Service
│   └── mobile_ios/    # iPad SwiftUI App & Shortcuts Integration
├── installer/         # Inno Setup Packaging Script (MAXSetup.exe)
├── scripts/           # Environment Setup & Execution Scripts
└── docs/              # Architecture & API Specifications
```

---

## ⚙️ Building Single-Click Windows Installer (`MAXSetup.exe`)

1. Install [Inno Setup 6](https://jrsoftware.org/isinfo.php).
2. Compile the desktop project in Release mode:
   ```bash
   cd d:\MAX\src\desktop\MAX.Desktop
   dotnet publish -c Release -r win-x64 --self-contained
   ```
3. Right-click `installer/max_installer.iss` -> **Compile**.
4. The generated installer will be saved at `d:\MAX\installer_output\MAXSetup.exe`.
