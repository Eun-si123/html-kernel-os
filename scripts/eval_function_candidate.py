#!/usr/bin/env python3
"""Bounded opt-in Linux function evaluator. No API calls, no host-code fallback."""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
from pathlib import Path
import random
import resource
import signal
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from compiler.diagnostics import describe
from compiler.htmlk import compile_html
from compiler.language import CompileError, parse

TASKS = {t["id"]: t for t in json.loads((ROOT/"agent-evals/function-tasks.json").read_text())["tasks"]}
MAX_SOURCE = 8192
MAX_LOG = 16384
BWRAP = Path("/usr/bin/bwrap")
PY_BUILTINS = ("abs", "min", "max", "sum", "len", "range", "int", "bool", "enumerate")
# Explicit common pure-function subset. Not a general-purpose Python judge.
PY_NODES = {
    ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.Return, ast.Assign,
    ast.AugAssign, ast.If, ast.For, ast.While, ast.Break, ast.Continue, ast.Pass,
    ast.Name, ast.Load, ast.Store, ast.Constant, ast.BinOp, ast.UnaryOp,
    ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.List, ast.Tuple, ast.Subscript,
    ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod, ast.LShift, ast.RShift,
    ast.BitAnd, ast.BitOr, ast.BitXor, ast.Invert, ast.UAdd, ast.USub,
    ast.And, ast.Or, ast.Not, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
}


class ContractError(ValueError):
    pass


def cases(task_id: str, seed: int) -> list[tuple[tuple[int, ...], int]]:
    """Independent Python math oracle; seed controls extra inputs, not answers."""
    rng = random.Random(seed)
    if task_id == "clamp":
        args = [(0,0,0),(0,1,10),(10,1,10),(11,1,10),(5,1,10),(1000,0,999)]
        for _ in range(24):
            lo,hi=sorted((rng.randrange(1001),rng.randrange(1001)))
            args.append((rng.randrange(1001),lo,hi))
        oracle=lambda x,lo,hi: min(max(x,lo),hi)
    elif task_id == "sum_to":
        args=[(n,) for n in range(33)]
        oracle=lambda n: n*(n+1)//2
    elif task_id == "digit_sum":
        args=[(n,) for n in [0,1,9,10,100,101,999,100000,999999]+[rng.randrange(1000000) for _ in range(24)]]
        oracle=lambda n: sum(int(c) for c in str(n))
    elif task_id == "gcd":
        args=[(0,0),(0,1),(1,0),(1000,1000),(999,1000),(12,18),(18,12),(610,987)]
        args += [(rng.randrange(1001),rng.randrange(1001)) for _ in range(24)]
        oracle=math.gcd
    elif task_id == "lookup_scaled":
        args=[(i,f) for i in range(4) for f in (0,1,32)]
        args += [(rng.randrange(4),rng.randrange(33)) for _ in range(24)]
        oracle=lambda i,f: (3,7,2,11)[i]*f
    else:
        raise ValueError("unknown task")
    return [(tuple(a),oracle(*a)) for a in args]


def prompt(task_id: str, language: str, documented: bool) -> str:
    task=TASKS[task_id]
    args=", ".join(task["params"])
    prefix=f'{task["description"]}\nImplement {task["function"]}({args}). Return the result; do not print it. Return source only, without Markdown or an entrypoint. Helpers are allowed.'
    if language=="htmlk":
        prefix+='\nLanguage: HTML Kernel Language (HTMLK). Return only function tag fragments. Every parameter and return type must be u64.'
        if documented:
            prefix+='\nCompiler-derived grammar (not task solutions):\n'+json.dumps(describe(),ensure_ascii=False,sort_keys=True)
            prefix+='\nA function has a final top-level return. Pure functions cannot print or access I/O. Expressions are quoted. for ranges are inclusive literal u64 endpoints; while has a literal max. Array values are comma-separated literals.'
    else:
        prefix+='\nLanguage: Python 3, pure integer functions only. No imports, attributes, decorators, annotations, or external state. Use basic assignments, conditionals, loops, lists/tuples and calls to helpers or these builtins: '+", ".join(PY_BUILTINS)+'.'
        if documented:
            prefix+='\nPython quick reference: def name(a, b): introduces a function; indent its body; return expression returns its value. Use if/elif/else, while condition, for i in range(start, stop), and list[index]. range excludes stop. // is integer floor division; % is remainder.'
    return prefix


def python_contract(source: str, task: dict) -> None:
    tree=ast.parse(source)
    if any(not isinstance(n,ast.FunctionDef) for n in tree.body):
        raise ContractError("only function definitions at module scope")
    funcs={}
    for fn in tree.body:
        if fn.name in funcs or fn.name in PY_BUILTINS or fn.name.startswith("_"):
            raise ContractError("duplicate/reserved function name")
        funcs[fn.name]=fn
        args=fn.args
        if fn.decorator_list or fn.returns is not None or args.posonlyargs or args.kwonlyargs or args.defaults or args.vararg or args.kwarg:
            raise ContractError("plain positional functions only, without annotations or decorators")
        if any(a.annotation is not None for a in args.args):
            raise ContractError("annotations are not in the comparison subset")
    fn=funcs.get(task["function"])
    if fn is None or [a.arg for a in fn.args.args]!=task["params"]:
        raise ContractError("required function signature does not match")
    for node in ast.walk(tree):
        if type(node) not in PY_NODES:
            raise ContractError(f"unsupported Python node: {type(node).__name__}")
        if isinstance(node,ast.FunctionDef) and node not in tree.body:
            raise ContractError("nested function not supported")
        if isinstance(node,(ast.Name,ast.arg)):
            name=node.id if isinstance(node,ast.Name) else node.arg
            if name.startswith("_"):
                raise ContractError("private names not permitted")
        if isinstance(node,ast.Constant) and (type(node.value) not in (int,bool) or abs(node.value)>2**64-1):
            raise ContractError("only bounded integer/boolean literals")
        if isinstance(node,ast.Call) and (not isinstance(node.func,ast.Name) or node.func.id not in set(funcs)|set(PY_BUILTINS) or node.keywords):
            raise ContractError("only positional calls to declared helpers or permitted builtins")


def htmlk_source(source: str, task: dict, args: list[tuple[int,...]]) -> str:
    # Candidate cannot replace grader entrypoint: one program root, only
    # functions before an independently generated explicit main.
    reports=[f'{task["function"]}('+','.join(map(str,a))+')' for a in args]
    driver=''.join(f'<print value="{e}"/>' for e in reports)
    full='<program>\n'+source+'\n<main>'+driver+'</main></program>'
    parsed=parse(full)
    fn=parsed.functions.get(task["function"])
    if fn is None or fn.params!=tuple(task["params"]) or fn.return_type!="u64" or any(v!="u64" for v in fn.param_types.values()):
        raise ContractError("required u64 function signature does not match")
    if len(parsed.statements)!=len(reports) or any(n.tag!="print" or n.attrs!={"value":e} for n,e in zip(parsed.statements,reports)):
        raise ContractError("candidate must not modify the grader entrypoint")
    return full


# Trusted driver contains inputs, never oracle outputs or seeds. The model's
# namespace contains only explicit pure builtins; it cannot refer to the driver.
PY_DRIVER = '''import builtins, json
from pathlib import Path
allowed = {name: getattr(builtins,name) for name in json.loads(Path("/input/builtins.json").read_text())}
scope = {"__builtins__": allowed}
exec(compile(Path("/input/candidate.py").read_text(), "candidate.py", "exec"), scope)
function = scope[Path("/input/function.txt").read_text()]
for args in json.loads(Path("/input/args.json").read_text()):
    result = function(*args)
    if type(result) is not int or not 0 <= result <= 2**64-1:
        raise ValueError("result must be a u64 integer")
    print(result)
'''


def limits():
    resource.setrlimit(resource.RLIMIT_CPU,(4,4))
    resource.setrlimit(resource.RLIMIT_AS,(384*1024**2,384*1024**2))
    resource.setrlimit(resource.RLIMIT_FSIZE,(MAX_LOG*16,MAX_LOG*16))
    resource.setrlimit(resource.RLIMIT_NOFILE,(64,64))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))


def isolated(folder: Path, command: list[str], *, timeout: float=12) -> tuple[int,bytes,bytes]:
    if not BWRAP.is_file():
        raise OSError("bubblewrap unavailable; refusing execution")
    # No network, home, host working directory, credentials or writable host
    # mount; /usr and libraries are still trusted host system dependencies.
    cmd=[str(BWRAP),"--die-with-parent","--new-session","--unshare-all","--cap-drop","ALL",
         "--clearenv","--setenv","PATH","/usr/bin:/bin","--setenv","LC_ALL","C",
         "--ro-bind","/usr","/usr","--ro-bind","/lib","/lib","--ro-bind","/lib64","/lib64",
         "--symlink","usr/bin","/bin","--proc","/proc","--dev","/dev",
         "--tmpfs","/tmp","--tmpfs","/work","--ro-bind",str(folder),"/input","--chdir","/work",
         *command]
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        p=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=out,stderr=err,
                           start_new_session=True,preexec_fn=limits,env={})
        try:
            rc=p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid,signal.SIGKILL)
            p.wait(timeout=3)
            raise
        out.seek(0); err.seek(0)
        stdout,stderr=out.read(MAX_LOG+1),err.read(MAX_LOG+1)
        if len(stdout)>MAX_LOG or len(stderr)>MAX_LOG:
            raise ContractError("candidate exceeded output limit")
        if stderr.startswith(b"bwrap:"):
            raise OSError("bubblewrap failed: "+stderr[:300].decode(errors="replace"))
        return rc,stdout,stderr


def grade(task_id: str, language: str, source: str, seed: int) -> dict:
    task=TASKS[task_id]
    start=time.monotonic()
    encoded=source.encode()
    result={"schema_version":1,"task":task_id,"language":language,
            "source_sha256":hashlib.sha256(encoded).hexdigest(),"source_bytes":len(encoded),
            "case_count":0,"passed_cases":0,"compile_ok":False}
    def finish(status,detail=None):
        result.update(status=status,elapsed_ms=round((time.monotonic()-start)*1000))
        if detail is not None:
            result["detail"]=str(detail)[:400]
        return result
    if not 0<len(encoded)<=MAX_SOURCE:
        return finish("contract_error","source size")
    checks=cases(task_id,seed)
    result["case_count"]=len(checks)
    args=[a for a,_ in checks]
    expected=[v for _,v in checks]
    try:
        with tempfile.TemporaryDirectory(prefix="htmlk-candidate-") as tmp:
            folder=Path(tmp)
            if language=="htmlk":
                full=htmlk_source(source,task,args)
                c=compile_html(full,target="linux")
                (folder/"candidate.c").write_text(c)
                # A fixed shell command compiles and executes in the same
                # isolated mount namespace; the candidate is never shell text.
                if not Path("/usr/bin/gcc").is_file():
                    raise OSError("GCC unavailable; refusing execution")
                command=["/bin/sh","-c",
                         "gcc -std=c11 -O2 -Wall -Wextra -Werror -fsanitize=undefined -fno-sanitize-recover=all /input/candidate.c -o /work/candidate || exit 101; printf 'HTMLK_EVAL_COMPILED\\n' >&2; /work/candidate"]
            elif language=="python":
                python_contract(source,task)
                compile(source,"candidate.py","exec") # syntax only
                result["compile_ok"]=True
                (folder/"candidate.py").write_text(source)
                (folder/"driver.py").write_text(PY_DRIVER)
                (folder/"args.json").write_text(json.dumps(args))
                (folder/"builtins.json").write_text(json.dumps(PY_BUILTINS))
                (folder/"function.txt").write_text(task["function"])
                command=["/usr/bin/python3","-I","-B","/input/driver.py"]
            else:
                raise ValueError("unknown language")
            rc,out,err=isolated(folder,command)
            if language=="htmlk":
                marker=b"HTMLK_EVAL_COMPILED\n"
                if err.startswith(marker):
                    result["compile_ok"]=True
                    err=err[len(marker):]
                elif rc==101:
                    return finish("compile_error",err.decode(errors="replace"))
            if rc==128+signal.SIGKILL or rc==-signal.SIGKILL or rc==128+signal.SIGXCPU or rc==-signal.SIGXCPU:
                return finish("timeout","CPU or sandbox kill limit")
            if not result["compile_ok"] and rc==0:
                return finish("infra_error","missing compilation marker")
            if rc!=0:
                return finish("runtime_error",f"exit {rc}")
            # Exact stdout: no extra lines, leading zeros, stderr, or junk.
            lines=out.splitlines(keepends=True)
            result["passed_cases"]=sum(line==f"{v}\n".encode() for line,v in zip(lines,expected))
            if out!=b"".join(f"{v}\n".encode() for v in expected) or err:
                return finish("wrong_output")
            return finish("pass")
    except (CompileError,SyntaxError,RecursionError) as exc:
        return finish("compile_error",exc)
    except ContractError as exc:
        return finish("contract_error",exc)
    except subprocess.TimeoutExpired:
        return finish("timeout")
    except OSError as exc:
        return finish("infra_error",exc)


def read_candidate(path: Path) -> str:
    # O_NOFOLLOW and fstat avoid symlink and special-file reads.
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("expected regular candidate file")
        data=f.read(MAX_SOURCE+1)
    if len(data)>MAX_SOURCE:
        raise ValueError("candidate exceeds byte limit")
    return data.decode("utf-8")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="action",required=True)
    for action in ("prompt","grade"):
        c=sub.add_parser(action)
        c.add_argument("--task",choices=sorted(TASKS),required=True)
        c.add_argument("--language",choices=("htmlk","python"),required=True)
        if action=="prompt":
            c.add_argument("--documented",action="store_true")
        else:
            c.add_argument("--candidate",type=Path,required=True)
            c.add_argument("--seed",type=int,required=True)
    a=p.parse_args()
    if a.action=="prompt":
        print(prompt(a.task,a.language,a.documented))
        return 0
    try:
        source=read_candidate(a.candidate)
    except (OSError,ValueError) as exc:
        p.error(str(exc))
    result=grade(a.task,a.language,source,a.seed)
    print(json.dumps(result,ensure_ascii=False,sort_keys=True))
    return 0 if result["status"]=="pass" else 2 if result["status"]=="infra_error" else 1


if __name__=="__main__":
    sys.exit(main())
