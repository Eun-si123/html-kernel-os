"""Optional local adapter: a GGUF chat model through `llama-cli`, greedy decoding.

Not imported by the repository's tests or CI. It exists so
`scripts/eval_language_comparison.py --adapter` can run a real model on a host
with no API key and no GPU, which is how the run in
docs/AGENT_LANGUAGE_COMPARISON.md was produced.

    # 1. a llama.cpp CLI build (upstream prebuilt release is enough)
    # 2. a GGUF file, for example Qwen2.5-Coder-0.5B-Instruct Q4_K_M

    export HTMLK_EVAL_LLAMA_CLI=/path/to/llama-cli
    export HTMLK_EVAL_GGUF=/path/to/model.gguf
    export HTMLK_EVAL_TOKENIZE=/path/to/llama-tokenize   # optional, for token counts

The adapter writes the conversation as a ChatML transcript (the model's own
template) and asks `llama-cli` to continue it once, per attempt. Every repair
turn therefore re-sends the whole transcript as one prompt, exactly the same
way for every compared language. Temperature is 0 and the seed is fixed, so a
rerun with the same binary and weights reproduces the text; that is
determinism on one machine, not portability across kernels or versions.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import time

CLI = (os.environ.get("HTMLK_EVAL_LLAMA_CLI") or shutil.which("llama-completion")
       or shutil.which("llama-cli"))
GGUF = os.environ.get("HTMLK_EVAL_GGUF")
TOKENIZE = os.environ.get("HTMLK_EVAL_TOKENIZE") or shutil.which("llama-tokenize")
SEED = os.environ.get("HTMLK_EVAL_SEED", "20261213")
THREADS = os.environ.get("HTMLK_EVAL_THREADS", "4")
_cache: dict[str, int] = {}


def _require():
    if not CLI or not Path(CLI).exists():
        raise SystemExit("set HTMLK_EVAL_LLAMA_CLI to a llama-cli binary")
    if not GGUF or not Path(GGUF).exists():
        raise SystemExit("set HTMLK_EVAL_GGUF to a GGUF model file")


def _transcript(messages: list[dict[str, str]]) -> str:
    parts = []
    for message in messages:
        parts.append(f"<|im_start|>{message['role']}\n{message['content']}<|im_end|>\n")
    parts.append("<|im_start|>assistant\n")
    return "".join(parts)


def count_tokens(text: str) -> int:
    """Token count from the model's own tokenizer, or -1 when it is unavailable."""
    if not TOKENIZE or not Path(TOKENIZE).exists():
        return -1
    if text in _cache:
        return _cache[text]
    done = subprocess.run([TOKENIZE, "-m", GGUF, "-p", text], capture_output=True, timeout=120)
    count = sum(1 for line in done.stdout.decode("utf-8", "replace").splitlines()
                if line.strip())
    _cache[text] = count
    return count


def generate(messages: list[dict[str, str]], max_new_tokens: int) -> dict:
    _require()
    prompt = _transcript(messages)
    started = time.time()
    done = subprocess.run(
        [CLI, "-m", GGUF, "-p", prompt, "-n", str(max_new_tokens),
         "--temp", "0", "--seed", SEED, "-t", THREADS, "--no-warmup", "--no-perf"],
        capture_output=True, timeout=900)
    # llama-cli draws a progress bar with bytes that are not always valid UTF-8.
    output = done.stdout.decode("utf-8", "replace")
    if done.returncode != 0:
        raise RuntimeError(f"llama-cli exited {done.returncode}: "
                           f"{done.stderr.decode('utf-8', 'replace')[-400:]}")
    # llama-completion echoes the prompt with its special tokens rendered as
    # nothing ("<|im_start|>user\n" becomes "user\n"), then the continuation.
    # Splitting on that rendering of the prompt leaves the continuation only.
    echo = prompt.replace("<|im_start|>", "").replace("<|im_end|>", "")
    tail = output.split(echo, 1)[-1]
    for marker in ("> EOF by user", "[ Prompt:", "\nExiting", "Exiting..."):
        if marker in tail:
            tail = tail[:tail.index(marker)]
    tail = tail.strip("\n")
    if tail.startswith("assistant\n"):
        tail = tail[len("assistant\n"):]
    text = tail.strip()
    return {
        "text": text,
        "prompt_tokens": count_tokens(prompt),
        "completion_tokens": count_tokens(text) if text else 0,
        "model": Path(GGUF).name,
        "seconds": round(time.time() - started, 2),
        "seed": SEED,
        "temperature": 0,
    }
