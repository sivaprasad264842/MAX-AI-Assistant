from fastapi import FastAPI, WebSocket
from pydantic import BaseModel
from app.stt.whisper_engine import WhisperSTTEngine
from app.tts.piper_engine import PiperTTSEngine

app = FastAPI(
    title="MAX Speech Engine",
    description="Offline STT (Faster-Whisper) & TTS (Piper) for MAX Assistant",
    version="1.0.0"
)

stt_engine = WhisperSTTEngine()
tts_engine = PiperTTSEngine()

class TTSRequestPayload(BaseModel):
    text: str
    voice_profile: str = "max_male_natural"

@app.get("/")
def read_root():
    return {
        "service": "MAX Speech Engine",
        "status": "ONLINE",
        "stt": "Faster-Whisper (CTranslate2)",
        "tts": "Piper ONNX Streaming TTS"
    }

@app.post("/api/v1/speech/transcribe")
def transcribe():
    # Demo endpoint returning structured STT result
    return stt_engine.transcribe_audio_bytes(b"dummy_audio")

@app.post("/api/v1/speech/synthesize")
def synthesize(payload: TTSRequestPayload):
    chunks = list(tts_engine.synthesize_stream(payload.text, payload.voice_profile))
    return {
        "text": payload.text,
        "voice_profile": payload.voice_profile,
        "audio_chunks_count": len(chunks),
        "sample_rate": 16000
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8001)
