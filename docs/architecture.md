# MAX System Architecture & Design Document

## 1. Overview
MAX is a local-first, distributed AI assistant ecosystem engineered for multi-device voice interaction, context preservation, OS automation, and dynamic model routing.

## 2. Core Modules
- **WinUI 3 Desktop App (`src/desktop`)**: C# .NET 9 MVVM presentation layer featuring an Iron Man HUD glassmorphism theme, live audio waveform canvas, system telemetry, and interactive command execution preview.
- **Java 21 Core Gateway (`src/backend`)**: Spring Boot micro-orchestrator managing memory entities, device state sync, and command plan parsing.
- **Local AI Engine (`src/ai_engine`)**: Python GGUF/llama.cpp/ONNX service with dynamic intent router for Fast (<300ms), Reasoning, Coding, and Vision model tiers.
- **Offline Speech Engine (`src/speech`)**: Faster-Whisper multi-lingual STT (English, Telugu, Hindi) and Piper low-latency streaming TTS.
- **Device Companions (`src/mobile_android`, `src/mobile_ios`)**:
  - Android: Jetpack Compose UI with official `AccessibilityService` for deep UI automation.
  - iPad: SwiftUI interface with Apple Shortcuts framework integration and encrypted file sync.

## 3. Communication Protocols
- **gRPC / Protocol Buffers**: Low-latency inter-service IPC between Gateway, AI Engine, and Speech Engine (`proto/*.proto`).
- **Encrypted WebSockets**: Real-time bidirection device state updates, heartbeat, and clipboard sync over local network.
