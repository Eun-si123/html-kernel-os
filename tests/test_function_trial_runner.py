"""Local HTTP fixture and actual grader integration; never call a model provider."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from scripts.run_function_trials import endpoint, make_plan, request, run, ProviderError, MAX_RESPONSE
from scripts.eval_function_candidate import isolated, TASKS
from tests.test_function_candidate_eval import HTMLK, PYTHON


class FakeServer:
    def __init__(self, respond):
        self.received=[]
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                owner.received.append((body,self.headers.get("Authorization")))
                status,payload=respond(body)
                if not isinstance(payload,bytes):
                    payload=json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            def log_message(self,*args):
                pass
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.url=f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
    def __enter__(self):
        self.thread.start()
        return self
    def __exit__(self,*args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def completion(source,usage=None):
    data={"model":"synthetic-fixture","choices":[{"message":{"content":source},"finish_reason":"stop"}]}
    if usage is not None:
        data["usage"]=usage
    return data


class TrialRunnerTests(unittest.TestCase):
    def test_plan_and_loopback_only(self):
        plan=make_plan(["model-a"],1,2,512)
        self.assertEqual(plan["max_requests"],40)
        self.assertEqual(len(plan["groups"]),4)
        for url in ("https://127.0.0.1:9999/v1/chat/completions",
                    "http://localhost:9999/v1/chat/completions",
                    "http://example.com:9999/v1/chat/completions",
                    "http://127.0.0.1:9999/v1/chat/completions?x=1",
                    "http://abc@127.0.0.1:9999/v1/chat/completions",
                    "http://127.0.0.1:9999/wrong"):
            with self.subTest(url=url),self.assertRaises(ValueError):
                endpoint(url)
        with self.assertRaises(ValueError):
            make_plan(["a","b"],3,3,512)

    def test_response_and_request_contract(self):
        with FakeServer(lambda body:(200,completion("def f(): return 0",
                        {"completion_tokens":7,"prompt_tokens":20}))) as srv:
            result=request(srv.url,"explicit-model",[{"role":"user","content":"public task"}],
                           key="test-only",max_tokens=128,timeout=3)
            self.assertEqual(result["source"],"def f(): return 0")
            self.assertEqual(result["output_tokens"],7)
            body,key=srv.received[0]
            self.assertEqual(body["model"],"explicit-model")
            self.assertEqual(body["max_tokens"],128)
            self.assertFalse(body["stream"])
            self.assertNotIn("tools",body)
            self.assertEqual(key,"Bearer test-only")

    def test_failure_responses_no_retry_no_secrets(self):
        fixtures=[(401,{"error":"private credential example"}),
                  (302,{}),(200,b"not-json"),(200,b"x"*(MAX_RESPONSE+1)),
                  (200,{"choices":[{"message":{"content":"x","tool_calls":[{}]}}]}),
                  (200,completion("x",{"completion_tokens":True})),
                  (200,completion("x",{"completion_tokens":129})),
                  (200,completion("\ud800"))]
        for status,payload in fixtures:
            with self.subTest(status=status),FakeServer(lambda body:(status,payload)) as srv:
                with self.assertRaises(ProviderError) as ctx:
                    request(srv.url,"m",[],key="",max_tokens=128,timeout=3)
                self.assertNotIn("private credential example",str(ctx.exception))
                self.assertEqual(len(srv.received),1)

    def test_provider_failure_retained_missing_denominator(self):
        plan=make_plan(["fixture"],1,2,128)
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"run"
            with FakeServer(lambda body:(429,{"error":"rate limit"})) as srv:
                summary=run(plan,out,lambda m,ms:request(srv.url,m,ms,key="",max_tokens=128,timeout=3),
                            seed_base=7,label="synthetic-http-fixture")
            self.assertEqual(summary["stopped_reason"],"provider_error")
            self.assertEqual(sum(g["provider_errors"] for g in summary["groups"]),1)
            self.assertEqual(sum(g["missing"] for g in summary["groups"]),19)
            self.assertEqual(len(srv.received),1)
            self.assertEqual(out.stat().st_mode & 0o777,0o700)
            with self.assertRaises(FileExistsError):
                run(plan,out,lambda *args:None,seed_base=7,label="fixture")

    def test_dry_run_never_calls(self):
        from scripts.run_function_trials import main
        with patch("sys.argv",["run","--model","fixture"]),patch("builtins.print"),patch("scripts.run_function_trials.request") as req:
            self.assertEqual(main(),0)
            req.assert_not_called()


class ActualGradingIntegration(unittest.TestCase):
    def test_whole_trial_with_repair_and_actual_grader(self):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                rc,out,err=isolated(Path(tmp),["/usr/bin/python3","-I","-c","print(42)"])
            except OSError as exc:
                self.skipTest(str(exc))
            if (rc,out,err)!=(0,b"42\n",b""):
                self.skipTest("namespace probe failed")
        first=[True]
        def respond(body):
            messages=body["messages"]
            text=messages[0]["content"]
            task=next(t for t in TASKS if f"Implement {t}(" in text)
            htmlk="Language: HTML Kernel Language" in text
            if first[0]:
                first[0]=False
                source='<function name="clamp" params="x:u64,lo:u64,hi:u64" returns="u64"><return value="0"/></function>'
            else:
                source=(HTMLK if htmlk else PYTHON)[task]
            return 200,completion(source,{"completion_tokens":12,"prompt_tokens":100})
        with tempfile.TemporaryDirectory() as tmp,FakeServer(respond) as srv:
            path=Path(tmp)/"run"
            plan=make_plan(["synthetic-fixture"],1,2,128)
            result=run(plan,path,lambda m,ms:request(srv.url,m,ms,key="",max_tokens=128,timeout=5),
                       seed_base=627,label="synthetic-http-fixture")
            self.assertIsNone(result["stopped_reason"])
            self.assertEqual(sum(g["first_pass"] for g in result["groups"]),19)
            self.assertEqual(sum(g["final_pass"] for g in result["groups"]),20)
            self.assertEqual(sum(g["retries"] for g in result["groups"]),1)
            self.assertEqual(sum(g["output_tokens_records"] for g in result["groups"]),21)
            self.assertEqual(len(srv.received),21)
            self.assertEqual(len(srv.received[1][0]["messages"]),3)
            self.assertIn("incorrect results",srv.received[1][0]["messages"][-1]["content"])
            self.assertNotIn("seed",json.dumps(srv.received[1][0]))
            self.assertEqual(len(list(path.glob("attempt-*.json"))),21)
            self.assertEqual(json.loads((path/"summary.json").read_text()),result)


if __name__=="__main__":
    unittest.main()
