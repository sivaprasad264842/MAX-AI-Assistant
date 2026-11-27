import re
from typing import Dict, Any

class ModelRouter:
    """
    Intelligent dynamic intent router for MAX AI Engine.
    Analyzes prompt intent, complexity, and domain to automatically select the optimal model tier.
    """
    
    def __init__(self):
        self.coding_keywords = {
            "code", "python", "java", "c#", "cpp", "javascript", "spring boot", "winui",
            "refactor", "debug", "compile", "docker", "git", "class", "function", "api", "bug"
        }
        self.reasoning_keywords = {
            "why", "analyze", "explain", "compare", "plan", "architecture", "math", "proof",
            "strategy", "step-by-step", "calculate", "design pattern"
        }
        self.vision_keywords = {
            "screen", "image", "screenshot", "read this window", "look at", "ocr", "qr", "chart"
        }

    def route_prompt(self, prompt: str, user_context: Dict[str, Any] = None) -> Dict[str, Any]:
        prompt_lower = prompt.lower()
        words = set(re.findall(r'\w+', prompt_lower))

        # Check Vision Tier
        if any(kw in prompt_lower for kw in self.vision_keywords):
            return {
                "tier": "MODEL_TIER_VISION",
                "recommended_model": "Qwen2-VL-7B-Instruct-GGUF",
                "confidence": 0.95,
                "requires_automation": True,
                "reasoning": "Detected visual / screenshot query keywords."
            }

        # Check Coder Tier
        if words.intersection(self.coding_keywords):
            return {
                "tier": "MODEL_TIER_CODER",
                "recommended_model": "Qwen2.5-Coder-7B-Instruct-GGUF",
                "confidence": 0.90,
                "requires_automation": "compile" in prompt_lower or "git" in prompt_lower,
                "reasoning": "Detected programming / technical development context."
            }

        # Check Reasoning Tier
        if words.intersection(self.reasoning_keywords) or len(prompt.split()) > 25:
            return {
                "tier": "MODEL_TIER_REASONING",
                "recommended_model": "DeepSeek-R1-Distill-Qwen-14B-GGUF",
                "confidence": 0.88,
                "requires_automation": False,
                "reasoning": "High complexity prompt requiring structured multi-step reasoning."
            }

        # Default to Fast Reply Tier for instant voice conversational response (< 300ms)
        return {
            "tier": "MODEL_TIER_FAST",
            "recommended_model": "Qwen2.5-3B-Instruct-GGUF",
            "confidence": 0.98,
            "requires_automation": "open" in prompt_lower or "send" in prompt_lower or "turn" in prompt_lower,
            "reasoning": "Low complexity conversational request routed to fast low-latency model."
        }
