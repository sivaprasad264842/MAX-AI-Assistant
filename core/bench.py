"""Voice-loop latency benchmark: end of speech -> first audio out."""
from __future__ import annotations

import time

import numpy as np

from core.agent import SYSTEM_PROMPT
from core.config import Config
from core.text import SpeechChunker
from llm.ollama import OllamaClient, OllamaProvider
from tools import build_registry

QUESTIONS = ["Hey Max, what's the capital of Japan?", "Hey Max, give me one tip for better sleep.",
             "Hey Max, how far away is the moon?"]


async def main(cfg: Config) -> int:
    from voice.stt import STT
    from voice.tts import TTS

    prof = cfg.active_profile()
    m = cfg.models_dir
    print(f"Profile {prof.name}: {prof.llm}, whisper {prof.stt.model}/{prof.stt.device}, Kokoro {cfg.voice.tts_model}\n")
    tts = TTS(m / "kokoro" / cfg.voice.tts_model, m / "kokoro" / "voices-v1.0.bin", cfg.voice.tts_voice)
    stt = STT(prof.stt.model, m, prof.stt.device, prof.stt.compute_type, cfg.voice.language,
              cpu_fallback=prof.stt.cpu_fallback, cuda_dirs=cfg.cuda_lib_dirs)
    print(f"Speech recognition: whisper {stt.name} on {stt.device}")
    tts.synth("warm up")
    client = OllamaClient(cfg.llm.ollama_url)
    llm = OllamaProvider(client, prof.llm, prof.llm_ctx, cfg.llm.keep_alive, num_gpu=prof.llm_num_gpu)
    tools = build_registry(cfg).stable_schemas()
    prime = [{"role": "system", "content": SYSTEM_PROMPT},
             {"role": "user", "content": "[context]\nreply style: chat\n[/context]\n\nhi"}]
    await client.warm(llm, prime, tools)  # load + cache the shared prompt prefix, like MAX does
    end_sil = cfg.voice.end_silence_ms / 1000
    totals = []
    for q in QUESTIONS:
        pcm24 = tts.synth(q).astype(np.float32) / 32768
        audio16 = np.interp(np.linspace(0, pcm24.size - 1, int(pcm24.size * 16000 / 24000)),
                            np.arange(pcm24.size), pcm24).astype(np.float32)
        t0 = time.perf_counter()
        heard = stt.transcribe(audio16)
        t_stt = time.perf_counter() - t0

        msgs = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "[context]\nreply style: spoken\n[/context]\n\n" + heard}]
        chunker = SpeechChunker()
        t1 = time.perf_counter()
        t_first_tok = t_sentence = None
        first = None
        reply = ""
        async for ev in llm.stream(msgs, tools, cfg.llm.temperature):
            if ev.type == "text":
                reply += ev.text
                if t_first_tok is None:
                    t_first_tok = time.perf_counter() - t1
                out = chunker.feed(ev.text)
                if out and first is None:
                    first, t_sentence = out[0], time.perf_counter() - t1
        if first is None:
            rest = chunker.flush()
            first, t_sentence = (rest[0] if rest else reply or "Okay."), time.perf_counter() - t1
        t2 = time.perf_counter()
        tts.synth(first)
        t_tts = time.perf_counter() - t2
        total = end_sil + t_stt + (t_sentence or 0) + t_tts
        totals.append(total)
        print(f"Q: {q}\n   heard: {heard!r}\n   reply: {reply.strip()[:90]!r}")
        print(f"   silence {end_sil:.2f}s + STT {t_stt:.2f}s + LLM first sentence {t_sentence or 0:.2f}s "
              f"(first token {t_first_tok or 0:.2f}s) + TTS {t_tts:.2f}s = {total:.2f}s\n")
    await client.close()
    print(f"Average end-of-speech -> first audio: {sum(totals) / len(totals):.2f}s "
          f"(target < 1.5s excluding the {end_sil:.1f}s end-of-speech wait: "
          f"{sum(totals) / len(totals) - end_sil:.2f}s)")
    return 0
