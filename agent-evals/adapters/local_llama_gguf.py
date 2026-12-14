"""Optional text-only Qwen/ChatML adapter using llama-completion.

Token accounting: this adapter reports the counts the runtime itself printed
(`common_perf_print`), never a count recovered by retokenizing printed text.

  * prompt tokens  = `prompt eval time = ... / N tokens` (a fresh process per
    call evaluates the whole ChatML transcript, so this is the prompt length).
  * completion     = `samplers time = ... / S tokens` minus those prompt
    tokens, i.e. the sampling calls made for generated tokens. The relation was
    measured on this binary and model: S = prompt_eval + generated for every
    budget and prompt length tried (see docs/AGENT_LANGUAGE_COMPARISON.md).

The earlier version of this adapter stripped the echoed prompt with an exact
string match and then retokenized what was left. When the CLI re-rendered the
prompt, that strip missed, prompt and role text stayed in the "completion", and
the count exceeded the generation budget (up to 1,482 with a 300-token limit).
Runtime counters cannot pick up prompt text, so they cannot repeat that error.
When a counter is missing the value stays None; unknown is not zero.

Grammar-constrained generation: set HTMLK_EVAL_GRAMMAR_FILE, or pass
`--grammar-file` to the comparison runner, which calls `configure_grammar()`.
The file is handed to llama.cpp unchanged (`--grammar-file`).
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

CLI = os.environ.get("HTMLK_EVAL_LLAMA_CLI") or shutil.which("llama-completion")
GGUF = os.environ.get("HTMLK_EVAL_GGUF")
SEED = os.environ.get("HTMLK_EVAL_SEED", "20261213")
THREADS = os.environ.get("HTMLK_EVAL_THREADS", "4")
GRAMMAR: str | None = os.environ.get("HTMLK_EVAL_GRAMMAR_FILE") or None

PROMPT_EVAL = re.compile(r"prompt eval time\s*=\s*[0-9.]+ ms\s*/\s*([0-9]+) tokens")
SAMPLERS = re.compile(r"samplers time\s*=\s*[0-9.]+ ms\s*/\s*([0-9]+) tokens")
DECODE = re.compile(r"eval time\s*=\s*[0-9.]+ ms\s*/\s*([0-9]+) runs")


def configure_grammar(path: str | None) -> None:
    """Use a GBNF file for every later call (None disables it)."""
    global GRAMMAR
    GRAMMAR = str(path) if path else None


def grammar_sha256(path: str | None = None) -> str | None:
    target = path or GRAMMAR
    if not target:
        return None
    return hashlib.sha256(Path(target).read_bytes()).hexdigest()


def _require():
    if not CLI or not Path(CLI).is_file():
        raise RuntimeError("set HTMLK_EVAL_LLAMA_CLI to a llama-completion binary")
    if not GGUF or not Path(GGUF).is_file():
        raise RuntimeError("set HTMLK_EVAL_GGUF to a ChatML GGUF model file")
    if GRAMMAR and not Path(GRAMMAR).is_file():
        raise RuntimeError(f"grammar file not found: {GRAMMAR}")


def _transcript(messages: list[dict[str, str]]) -> str:
    return "".join(f"<|im_start|>{message['role']}\n{message['content']}<|im_end|>\n"
                   for message in messages) + "<|im_start|>assistant\n"


def usage_from_stderr(stderr: str) -> dict[str, int | None]:
    """Read the runtime's own token counters; never retokenize text."""
    prompt = PROMPT_EVAL.findall(stderr)
    samplers = SAMPLERS.findall(stderr)
    if not prompt or not samplers:
        return {"prompt_tokens": None, "completion_tokens": None,
                "samplers_tokens": None, "decode_runs": None}
    prompt_tokens = int(prompt[-1])
    samplers_tokens = int(samplers[-1])
    completion = samplers_tokens - prompt_tokens
    decodes = DECODE.findall(stderr)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion if completion >= 0 else None,
        "samplers_tokens": samplers_tokens,
        "decode_runs": int(decodes[-1]) if decodes else None,
    }


def generate(messages: list[dict[str, str]], max_new_tokens: int) -> dict:
    _require()
    prompt = _transcript(messages)
    started = time.monotonic()
    # Completion mode takes an already rendered prompt. Do not render it a
    # second time, echo it, or interpret C/Rust escape sequences in it.
    command = [CLI, "-m", GGUF, "-p", prompt, "-n", str(max_new_tokens),
               "--temp", "0", "--seed", SEED, "-t", THREADS, "--no-warmup",
               "--no-conversation", "--no-display-prompt", "--no-escape"]
    if GRAMMAR:
        command += ["--grammar-file", GRAMMAR]
    done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=900)
    if done.returncode != 0:
        raise RuntimeError(f"llama-completion exited {done.returncode}: "
                           f"{done.stderr.decode('utf-8', 'replace')[-400:]}")
    text = done.stdout.decode("utf-8", "strict")
    rendered = prompt.replace("<|im_start|>", "").replace("<|im_end|>", "")
    if prompt in text or rendered in text or "<|im_start|>system" in text:
        raise RuntimeError("unexpected prompt echo; refusing contaminated completion")
    usage = usage_from_stderr(done.stderr.decode("utf-8", "replace"))
    return {"text": text, **usage,
            "model": Path(GGUF).name, "seconds": round(time.monotonic() - started, 2),
            "seed": SEED, "temperature": 0, "grammar_sha256": grammar_sha256()}
