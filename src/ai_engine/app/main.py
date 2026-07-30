import asyncio
import time
from fastapi import FastAPI, WebSocket, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional, List, Dict, Any

from app.router.model_router import ModelRouter
from app.llm.model_loader import ModelLoader

app = FastAPI(
    title="MAX AI Engine",
    description="Local Multi-Modal AI Engine for MAX Assistant Ecosystem",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

router = ModelRouter()
loader = ModelLoader()

class PromptPayload(BaseModel):
    prompt: str
    session_id: Optional[str] = "default_session"
    forced_tier: Optional[str] = None
    user_context: Optional[Dict[str, Any]] = None

class RouteRequest(BaseModel):
    prompt: str

@app.get("/")
def read_root():
    return {
        "service": "MAX AI Engine",
        "status": "ONLINE",
        "gpu_layers": loader.gpu_layers,
        "engine": "FastAPI + GGUF / llama.cpp / DirectML"
    }

@app.post("/api/v1/ai/route")
def route_intent(payload: RouteRequest):
    return router.route_prompt(payload.prompt)

@app.post("/api/v1/ai/generate")
def generate_text(payload: PromptPayload):
    routing_res = router.route_prompt(payload.prompt, payload.user_context)
    selected_model = routing_res["recommended_model"]
    
    full_text = ""
    start_time = time.time()
    chunks = list(loader.generate_stream(payload.prompt, selected_model))
    for chunk in chunks:
        full_text += chunk["text_chunk"]
    
    total_latency = (time.time() - start_time) * 1000
    
    return {
        "prompt": payload.prompt,
        "response": full_text,
        "tier": routing_res["tier"],
        "model_used": selected_model,
        "latency_ms": round(total_latency, 2),
        "requires_automation": routing_res["requires_automation"]
    }

@app.websocket("/ws/ai/stream")
async def websocket_ai_stream(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            data = await websocket.receive_json()
            prompt = data.get("prompt", "")
            routing_res = router.route_prompt(prompt)
            model_name = routing_res["recommended_model"]
            
            for chunk in loader.generate_stream(prompt, model_name):
                await websocket.send_json(chunk)
                await asyncio.sleep(0.02) # Streaming delay simulation
    except Exception as e:
        print(f"WebSocket closed: {e}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
