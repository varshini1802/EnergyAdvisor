import json
import os
import requests

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.1:latest")


def generate_with_ollama(prompt, response_format=None, timeout=(0.8, 90.0)):
    """
    Send a generation prompt to the local Ollama instance using Llama 3.1.
    Raises requests exceptions on connection/timeout failure so callers can fall back.
    """
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
    }
    if response_format:
        payload["format"] = response_format

    kwargs = {"json": payload, "timeout": timeout}
    if "127.0.0.1" in OLLAMA_URL or "localhost" in OLLAMA_URL:
        kwargs["proxies"] = {"http": None, "https": None}

    response = requests.post(OLLAMA_URL, **kwargs)
    response.raise_for_status()
    response_json = response.json()
    return response_json.get("response", "")


def extract_combined_response(response_text):
    """
    Safely extract the 'explanation' and 'tips' fields from an Ollama JSON response.
    """
    if not response_text:
        return None

    start_idx = response_text.find("{")
    end_idx = response_text.rfind("}")

    if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
        json_str = response_text[start_idx : end_idx + 1]
        try:
            data = json.loads(json_str)
            if isinstance(data, dict) and "explanation" in data and "tips" in data:
                return data
        except json.JSONDecodeError:
            pass

    try:
        data = json.loads(response_text.strip())
        if isinstance(data, dict) and "explanation" in data and "tips" in data:
            return data
    except json.JSONDecodeError:
        pass

    return None
