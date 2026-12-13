#!/usr/bin/env python3
"""Opt-in, bounded model trial client for a trusted loopback OpenAI-compatible API."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

if __package__:
    from .eval_function_candidate import ROOT, TASKS, MAX_SOURCE, grade, prompt, isolated
    from .summarize_function_trials import summarize
else:
    from eval_function_candidate import ROOT, TASKS, MAX_SOURCE, grade, prompt, isolated
    from summarize_function_trials import summarize

MAX_RESPONSE = 128 * 1024
MAX_CALLS = 120
REPAIR = {
    "wrong_output": "The implementation returned incorrect results on independent inputs.",
    "compile_error": "The implementation did not compile under the stated language contract.",
    "contract_error": "The implementation violated the required source or function contract.",
    "runtime_error": "The implementation failed during execution.",
    "timeout": "The implementation exceeded the execution limit.",
}


class ProviderError(Exception):
    pass


def endpoint(url):
    u = urlsplit(url)
    if (u.scheme != "http" or u.hostname not in ("127.0.0.1", "::1")
            or u.username is not None or u.password is not None or u.query or u.fragment
            or u.path != "/v1/chat/completions" or u.port is None):
        raise ValueError("endpoint must be explicit HTTP loopback /v1/chat/completions")
    return u.hostname, u.port, u.path


def request(url, model, messages, *, key, max_tokens, timeout):
    host, port, path = endpoint(url)
    body = json.dumps({"model":model,"messages":messages,"stream":False,
                       "temperature":0,"max_tokens":max_tokens}).encode()
    headers={"Content-Type":"application/json","Accept":"application/json"}
    if key:
        headers["Authorization"]="Bearer "+key
    conn=http.client.HTTPConnection(host,port,timeout=timeout)
    start=time.monotonic()
    try:
        conn.request("POST",path,body=body,headers=headers)
        response=conn.getresponse()
        if response.status != 200:
            # Never copy provider error body (may contain secrets).
            raise ProviderError(f"HTTP {response.status}")
        if response.getheader("Content-Encoding","identity") != "identity":
            raise ProviderError("unsupported response encoding")
        # Check elapsed time between reads in addition to the socket timeout.
        # The local gateway is trusted; this is not a hard network deadline.
        parts=[]
        total=0
        while True:
            remaining=timeout-(time.monotonic()-start)
            if remaining<=0:
                raise ProviderError("response deadline exceeded")
            if conn.sock is not None:
                conn.sock.settimeout(remaining)
            chunk=response.read1(min(8192,MAX_RESPONSE+1-total))
            if not chunk:
                break
            parts.append(chunk)
            total+=len(chunk)
            if total>MAX_RESPONSE:
                raise ProviderError("response exceeds byte limit")
        try:
            data=json.loads(b"".join(parts))
            choices=data["choices"]
            if len(choices)!=1:
                raise ValueError("expected exactly one choice")
            message=choices[0]["message"]
            if message.get("tool_calls") or message.get("function_call"):
                raise ValueError("tool call not permitted")
            source=message["content"]
            if not isinstance(source,str):
                raise ValueError("expected text content")
            source.encode("utf-8")  # reject malformed escaped surrogate text
            usage=data.get("usage") or {}
            output_tokens=usage.get("completion_tokens")
            input_tokens=usage.get("prompt_tokens")
            for n in (output_tokens,input_tokens):
                if n is not None and (type(n) is not int or n<0):
                    raise ValueError("invalid provider usage")
            if output_tokens is not None and output_tokens > max_tokens:
                raise ValueError("completion usage exceeds requested token budget")
            # Retain only relevant fields, never arbitrary headers or payload.
            return {"source":source,"output_tokens":output_tokens,
                    "input_tokens":input_tokens,"returned_model":str(data.get("model",""))[:200],
                    "finish_reason":str(choices[0].get("finish_reason",""))[:80],
                    "generation_ms":round((time.monotonic()-start)*1000)}
        except (KeyError,TypeError,ValueError,AttributeError) as exc:
            raise ProviderError("malformed completion response") from exc
    except (OSError,http.client.HTTPException) as exc:
        raise ProviderError(type(exc).__name__) from exc
    finally:
        conn.close()


def make_plan(models, trials, attempts, max_tokens):
    if not models or len(models)!=len(set(models)) or any(
        not isinstance(m,str) or not 1<=len(m)<=200 or any(c.isspace() for c in m)
        for m in models):
        raise ValueError("explicit unique model IDs required")
    if not 1<=trials<=3 or not 1<=attempts<=3 or not 64<=max_tokens<=2048:
        raise ValueError("bounded trials/attempts/tokens required")
    groups=[dict(model=m,language=l,condition=c,trials=trials)
            for m in models for l in ("htmlk","python") for c in ("plain","documented")]
    maximum=len(groups)*len(TASKS)*trials*attempts
    if maximum>MAX_CALLS:
        raise ValueError("plan exceeds request budget")
    return {"schema_version":1,"groups":groups,"attempt_cap":attempts,
            "max_tokens":max_tokens,"max_requests":maximum}


def write_json(path,data):
    with path.open("x",encoding="utf-8") as f:
        json.dump(data,f,ensure_ascii=False,indent=2)
        f.write("\n")


def run(plan, out, call, *, seed_base, label):
    # New private directory only; no silent overwrite or resumed re-billing.
    out.mkdir(mode=0o700,parents=False,exist_ok=False)
    tracked=["agent-evals/function-tasks.json","scripts/eval_function_candidate.py",
             "scripts/run_function_trials.py","scripts/summarize_function_trials.py"]
    tracked += [str(p.relative_to(ROOT)) for p in sorted((ROOT/"compiler").glob("*.py"))]
    manifest={"schema_version":1,"transport":label,"seed_base":seed_base,
              "request_parameters":{"temperature":0,"stream":False,"max_tokens":plan["max_tokens"]},
              "git_head":subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
              "file_sha256":{p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in tracked}}
    write_json(out/"plan.json",plan)
    write_json(out/"manifest.json",manifest)
    rows=[]
    stopped=None
    # Interleave language/condition for each task rather than run one language first.
    with (out/"attempts.jsonl").open("x",encoding="utf-8") as log:
        for trial in range(1,max(g["trials"] for g in plan["groups"])+1):
            for task_index,task in enumerate(TASKS):
                for group in plan["groups"]:
                    if trial>group["trials"]:
                        continue
                    model,language,condition=(group[k] for k in ("model","language","condition"))
                    seed=seed_base+trial*100+task_index
                    messages=[{"role":"user","content":prompt(task,language,condition=="documented")}]
                    for attempt in range(1,plan["attempt_cap"]+1):
                        record=dict(model=model,language=language,condition=condition,task=task,
                                    trial=trial,attempt=attempt,seed=seed)
                        try:
                            completion=call(model,messages)
                        except ProviderError as exc:
                            record.update(status="provider_error",compile_ok=None,detail=str(exc))
                            stopped="provider_error"  # no hidden retry/fallback to another model
                        else:
                            source=completion["source"]
                            if len(source.encode())>MAX_SOURCE or not source.strip():
                                result={"status":"contract_error","compile_ok":False,"detail":"empty or oversized output"}
                            else:
                                result=grade(task,language,source,seed)
                            record.update({k:v for k,v in result.items() if k not in ("task","language","schema_version")})
                            record.update({k:v for k,v in completion.items() if k!="source"})
                            if result["status"]=="infra_error":
                                stopped="infra_error"
                            # Raw text remains local, not sent to another model except same trial repair.
                            write_json(out/f"attempt-{len(rows)+1:04d}.json",
                                       {"messages":messages,"completion":completion})
                        if record["status"]=="provider_error":
                            write_json(out/f"attempt-{len(rows)+1:04d}.json",
                                       {"messages":messages,"provider_error":record["detail"]})
                        log.write(json.dumps(record,ensure_ascii=False)+"\n")
                        log.flush()
                        os.fsync(log.fileno())
                        rows.append(record)
                        if stopped or record["status"]=="pass":
                            break
                        messages=messages+[{"role":"assistant","content":completion["source"]},
                                           {"role":"user","content":REPAIR.get(record["status"],"The attempt failed.")+" Return corrected source only."}]
                    if stopped:
                        break
                if stopped:
                    break
            if stopped:
                break
    summary=summarize(plan,rows)
    summary["stopped_reason"]=stopped
    summary["transport"]=label
    write_json(out/"summary.json",summary)
    return summary


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",action="append",required=True)
    p.add_argument("--trials",type=int,default=1)
    p.add_argument("--attempts",type=int,default=2)
    p.add_argument("--max-tokens",type=int,default=512)
    p.add_argument("--seed",type=int,default=627)
    p.add_argument("--endpoint",default="http://127.0.0.1:20128/v1/chat/completions")
    p.add_argument("--timeout",type=int,default=30)
    p.add_argument("--out",type=Path)
    p.add_argument("--execute",action="store_true",help="explicitly authorize model calls and their provider cost")
    a=p.parse_args()
    try:
        plan=make_plan(a.model,a.trials,a.attempts,a.max_tokens)
        endpoint(a.endpoint)
        if not 1<=a.timeout<=90:
            raise ValueError("timeout must be 1..90")
        if not a.execute:
            print(json.dumps(plan,indent=2))
            return 0
        if a.out is None:
            raise ValueError("--out required with --execute")
        # Refuse to spend provider requests if actual sandbox/toolchain is absent.
        with tempfile.TemporaryDirectory(prefix="htmlk-trial-preflight-") as tmp:
            rc,stdout,stderr=isolated(Path(tmp),["/bin/sh","-c","gcc --version >/dev/null && python3 -I -B -c 'print(42)'"])
            if (rc,stdout,stderr)!=(0,b"42\n",b""):
                raise ValueError("sandbox/toolchain preflight failed; no model requests sent")
        key=os.environ.get("HTMLK_EVAL_API_KEY","")
        if any(c in key for c in "\r\n"):
            raise ValueError("invalid API credential")
        def call(model,messages):
            return request(a.endpoint,model,messages,key=key,max_tokens=a.max_tokens,timeout=a.timeout)
        summary=run(plan,a.out,call,seed_base=a.seed,label="loopback-openai-compatible")
        print(json.dumps(summary,indent=2))
        return 2 if summary["stopped_reason"] else 0
    except (OSError,ValueError,KeyError,subprocess.TimeoutExpired) as exc:
        p.error(str(exc))


if __name__=="__main__":
    sys.exit(main())
