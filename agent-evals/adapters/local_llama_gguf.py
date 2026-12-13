"""Optional text-only Qwen/ChatML adapter using llama-completion.

Use llama-server and the comparison runner's --endpoint for authoritative
token usage. Retokenizing printed text cannot recover the generated token
IDs (including special tokens); CLI token counts are deliberately unknown.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import time

CLI = os.environ.get("HTMLK_EVAL_LLAMA_CLI") or shutil.which("llama-completion")
GGUF = os.environ.get("HTMLK_EVAL_GGUF")
SEED = os.environ.get("HTMLK_EVAL_SEED", "20261213")
THREADS = os.environ.get("HTMLK_EVAL_THREADS", "4")


def _require():
    if not CLI or not Path(CLI).is_file():
        raise RuntimeError("set HTMLK_EVAL_LLAMA_CLI to a llama-completion binary")
    if not GGUF or not Path(GGUF).is_file():
        raise RuntimeError("set HTMLK_EVAL_GGUF to a ChatML GGUF model file")


def _transcript(messages: list[dict[str, str]]) -> str:
    return "".join(f"<|im_start|>{message['role']}\n{message['content']}<|im_end|>\n"
                   for message in messages) + "<|im_start|>assistant\n"


def generate(messages: list[dict[str, str]], max_new_tokens: int) -> dict:
    _require()
    prompt = _transcript(messages)
    started = time.monotonic()
    # Completion mode takes an already rendered prompt. Do not render it a
    # second time, echo it, or interpret C/Rust escape sequences in it.
    done = subprocess.run(
        [CLI, "-m", GGUF, "-p", prompt, "-n", str(max_new_tokens),
         "--temp", "0", "--seed", SEED, "-t", THREADS, "--no-warmup",
         "--no-perf", "--no-conversation", "--no-display-prompt", "--no-escape"],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=900)
    if done.returncode != 0:
        raise RuntimeError(f"llama-completion exited {done.returncode}: "
                           f"{done.stderr.decode('utf-8', 'replace')[-400:]}")
    text = done.stdout.decode("utf-8", "strict")
    rendered = prompt.replace("<|im_start|>", "").replace("<|im_end|>", "")
    if prompt in text or rendered in text or "<|im_start|>system" in text:
        raise RuntimeError("unexpected prompt echo; refusing contaminated completion")
    return {"text": text, "prompt_tokens": None, "completion_tokens": None,
            "model": Path(GGUF).name, "seconds": round(time.monotonic() - started, 2),
            "seed": SEED, "temperature": 0}
