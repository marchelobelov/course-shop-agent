"""Два способа запустить одну и ту же модель. Агент получает текст и счётчики."""
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

MLX_MODEL = "mlx-community/Qwen2.5-3B-Instruct-4bit"
MLX_REVISION = "4f83f8f146fdf28b512a06562b671d7af4fab457"
LOCAL_WEIGHTS = Path(__file__).parent / "runtime" / "qwen2.5-3b"


def load_model():
    backend = os.getenv("AGENT_BACKEND", "mlx")
    if backend == "mlx":
        from mlx_lm import load, stream_generate
        from mlx_lm.sample_utils import make_sampler

        name = os.getenv("AGENT_MODEL", MLX_MODEL)
        path = str(LOCAL_WEIGHTS) if name == MLX_MODEL and LOCAL_WEIGHTS.is_dir() else name
        revision = MLX_REVISION if path == MLX_MODEL else None
        model, tokenizer = load(path, revision=revision)
        sampler = make_sampler(temp=0.1, top_p=0.9)

        def ask(messages, max_tokens):
            prompt = tokenizer.apply_chat_template(messages, add_generation_prompt=True, tokenize=False)
            chunks = []
            for part in stream_generate(model, tokenizer, prompt, max_tokens=max_tokens, sampler=sampler):
                chunks.append(part.text)
            return "".join(chunks), part.prompt_tokens, part.generation_tokens

        return ask, name

    if backend != "ollama":
        raise ValueError("AGENT_BACKEND: укажите mlx или ollama.")
    name = os.getenv("AGENT_MODEL", "qwen2.5:3b")
    url = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/") + "/api/chat"

    def ask(messages, max_tokens):
        body = {"model": name, "messages": messages, "stream": False,
                "options": {"temperature": 0.1, "num_predict": max_tokens}}
        request = Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urlopen(request, timeout=120) as response:
            result = json.load(response)
        return result["message"]["content"], result["prompt_eval_count"], result["eval_count"]

    return ask, name
