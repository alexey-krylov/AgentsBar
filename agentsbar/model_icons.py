"""Recognize model families independently of gateways and client applications."""

import re

# Only bundled asset names may reach the renderer. Model IDs can come from untrusted files.
FAMILIES = {
    "openai": ("gpt", "chatgpt", "codex", "o1", "o3", "o4"),
    "anthropic": ("claude",),
    "google": ("gemini", "gemma"),
    "kimi": ("kimi", "moonshot"),
    "zai": ("glm",),
    "qwen": ("qwen", "qwq"),
    "deepseek": ("deepseek",),
    "meta": ("llama",),
    "mistral": ("mistral", "mixtral", "codestral", "devstral"),
    "xai": ("grok",),
    "minimax": ("minimax",),
}


def model_icon(model):
    if not isinstance(model, str):
        return None
    name = model.strip().lower().rsplit("/", 1)[-1]
    for icon, prefixes in FAMILIES.items():
        for prefix in prefixes:
            if name.startswith(prefix) and (len(name) == len(prefix) or not name[len(prefix)].isalpha()):
                return icon
    # A Kimi Code catalog can use short model IDs, e.g. kimi-code/k3.2-flash.
    if re.search(r"(?:^|/)(?:kimi-code|moonshotai|kimi)/k\d", model.lower()):
        return "kimi"
    return None
