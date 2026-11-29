#!/usr/bin/env python3
"""Run only the repository's trusted fixed fixtures; not a model-output sandbox."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoding",help="optional installed tiktoken encoding; not model billing usage")
    args=parser.parse_args()
    encoder=None
    if args.encoding:
        try:
            import tiktoken
            encoder=tiktoken.get_encoding(args.encoding)
        except (ImportError,ValueError) as exc:
            parser.error(str(exc))
    suite=json.loads((ROOT/"agent-evals/language-usability.json").read_text())
    rows=[]
    with tempfile.TemporaryDirectory(prefix="htmlk-usability-") as directory:
        path=Path(directory)/"fixture.html"
        for task in suite["tasks"]:
            row={"id":task["id"]}
            for variant in ("legacy","current","python"):
                source=task[variant]
                if variant=="python":
                    cmd=[sys.executable,"-c",source]
                else:
                    path.write_text(source,encoding="utf-8")
                    cmd=[sys.executable,str(ROOT/"scripts/htmlk.py"),"run",str(path)]
                result=subprocess.run(cmd,capture_output=True,timeout=15,cwd=ROOT)
                expected=task["expected"].encode()
                if (result.returncode,result.stdout,result.stderr)!=(0,expected,b""):
                    raise RuntimeError((task["id"],variant,result.returncode,result.stdout,result.stderr))
                row[variant]={"bytes":len(source.encode()),"non_whitespace":sum(not c.isspace() for c in source),
                              "lines":len(source.splitlines()),"output_verified":True,
                              "tokens":len(encoder.encode(source)) if encoder else None}
            rows.append(row)
    print(json.dumps({"schema_version":1,"scope":"fixed trusted examples, not human or LLM trials",
                      "token_encoding":args.encoding,"tasks":rows},indent=2))


if __name__=="__main__":
    main()
