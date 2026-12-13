"""Optional local adapter: Qwen2.5-0.5B-Instruct (int8 ONNX) on CPU, greedy decoding.

This file is not imported by the repository's tests or by CI. It exists so that
`scripts/eval_language_comparison.py --adapter` can run a real model on a host
with no API key and no GPU.

**It did not produce the recorded pilot.** On this host the int8 graph
dequantises `lm_head` to 544 MB per forward pass; a one-sentence smoke prompt
(43 tokens, 1.8 GB RSS) generated a correct C answer, and a real comparison
prompt (300-900 tokens) failed with `std::bad_alloc` in `/lm_head/MatMul` before
the first cell, under the host's 2 GB data limit. The recorded run in
docs/AGENT_LANGUAGE_COMPARISON.md used agent-evals/adapters/local_llama_gguf.py
instead, which needs no dequantisation buffer. Use this adapter only where
several GB of RAM are available, and expect the first run to be slow.

Requirements (not repository dependencies):

    pip install onnxruntime transformers
    # weights: onnx-community/Qwen2.5-0.5B-Instruct, file onnx/model_int8.onnx

Set the snapshot path, for example:

    export HTMLK_EVAL_ONNX=$HOME/.cache/huggingface/hub/models--onnx-community--Qwen2.5-0.5B-Instruct/snapshots/<rev>

Decoding is greedy (argmax) with no sampling, so a rerun on the same weights and
runtime gives the same text. That is determinism on one machine, not a claim of
reproducibility across CPU kernels or library versions.
"""
from __future__ import annotations

import glob
import os
import time

import numpy as np
import onnxruntime as ort
from transformers import AutoTokenizer

MODEL_ID = "onnx-community/Qwen2.5-0.5B-Instruct"
EOS = (151645, 151643)  # <|im_end|>, <|endoftext|>
_session = None
_tokenizer = None


def _model_path() -> str:
    configured = os.environ.get("HTMLK_EVAL_ONNX")
    if configured:
        candidate = os.path.join(configured, "onnx", "model_int8.onnx")
        if os.path.exists(candidate):
            return candidate
        raise SystemExit(f"no onnx/model_int8.onnx under {configured}")
    pattern = os.path.join(
        os.environ.get("HF_HOME", os.path.expanduser("~/.cache/huggingface")), "hub",
        "models--onnx-community--Qwen2.5-0.5B-Instruct", "snapshots", "*",
        "onnx", "model_int8.onnx")
    found = sorted(glob.glob(pattern))
    if not found:
        raise SystemExit("Qwen2.5-0.5B-Instruct int8 ONNX weights not found; "
                         "set HTMLK_EVAL_ONNX to a snapshot directory")
    return found[0]


def _load():
    global _session, _tokenizer
    if _session is None:
        options = ort.SessionOptions()
        options.intra_op_num_threads = int(os.environ.get("HTMLK_EVAL_THREADS", "4"))
        # The arena is disabled because the embedding dequantisation buffer is
        # 544 MB on this model and a 2 GB data limit refuses it otherwise.
        options.enable_cpu_mem_arena = False
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        _session = ort.InferenceSession(_model_path(), options,
                                        providers=["CPUExecutionProvider"])
        _tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
    return _session, _tokenizer


def count_tokens(text: str) -> int:
    _, tokenizer = _load()
    return len(tokenizer(text)["input_ids"])


def _step(session, names, outputs, past, ids, position_start):
    """One forward pass over `ids` with the KV cache in `past`, updated in place."""
    feed = {"input_ids": ids}
    if "attention_mask" in names:
        total = position_start + ids.shape[1]
        feed["attention_mask"] = np.ones((1, total), dtype=np.int64)
    if "position_ids" in names:
        feed["position_ids"] = np.arange(position_start, position_start + ids.shape[1],
                                         dtype=np.int64).reshape(1, -1)
    feed.update(past)
    result = session.run(None, feed)
    values = dict(zip([item.name for item in session.get_outputs()], result))
    for name in list(past):
        present = "present" + name[len("past_key_values"):]
        if present in outputs:
            past[name] = values[present]
    return result[0]


def generate(messages: list[dict[str, str]], max_new_tokens: int) -> dict:
    session, tokenizer = _load()
    prompt = tokenizer.apply_chat_template(messages, tokenize=False,
                                           add_generation_prompt=True)
    prompt_ids = tokenizer(prompt)["input_ids"]
    names = [item.name for item in session.get_inputs()]
    outputs = {item.name for item in session.get_outputs()}
    past = {name: np.zeros((1, 2, 0, 64), dtype=np.float32)
            for name in names if name.startswith("past_key_values")}

    # Prefill in chunks: the int8 graph computes logits for the whole sequence,
    # which is 4 bytes x 151936 per position, so one 900-token pass needs 547 MB
    # and fails under this host's 2 GB data limit. Chunking keeps the peak near
    # 60 MB and does not change the result (the KV cache carries the context).
    chunk = int(os.environ.get("HTMLK_EVAL_PREFILL", "96"))
    started = time.time()
    logits = None
    for start in range(0, len(prompt_ids), chunk):
        piece = np.array([prompt_ids[start:start + chunk]], dtype=np.int64)
        logits = _step(session, names, outputs, past, piece, start)
    produced: list[int] = []
    position = len(prompt_ids)
    for _ in range(max_new_tokens):
        token = int(np.argmax(logits[0, -1]))
        if token in EOS:
            break
        produced.append(token)
        logits = _step(session, names, outputs, past,
                       np.array([[token]], dtype=np.int64), position)
        position += 1
    text = tokenizer.decode(produced)
    return {
        "text": text,
        "prompt_tokens": int(len(prompt_ids)),
        "completion_tokens": len(produced),
        "model": MODEL_ID + " (int8 onnx, greedy)",
        "seconds": round(time.time() - started, 2),
    }
