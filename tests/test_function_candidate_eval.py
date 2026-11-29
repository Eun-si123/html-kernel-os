"""Independent result oracles and candidate-contract regression checks."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.eval_function_candidate import (
    TASKS, cases, grade, prompt, python_contract, htmlk_source,
    ContractError, isolated, read_candidate,
)

HTMLK={
    "clamp":'<function name="clamp" params="x:u64,lo:u64,hi:u64" returns="u64"><if test="x < lo"><return value="lo"/></if><if test="x > hi"><return value="hi"/></if><return value="x"/></function>',
    "sum_to":'<function name="sum_to" params="n:u64" returns="u64"><let name="s" value="0"/><for name="i" from="1" to="32"><if test="i > n"><break/></if><set name="s" value="s+i"/></for><return value="s"/></function>',
    "digit_sum":'<function name="digit_sum" params="n:u64" returns="u64"><let name="s" value="0"/><while test="n > 0" max="6"><set name="s" value="s+n%10"/><set name="n" value="n/10"/></while><return value="s"/></function>',
    "gcd":'<function name="gcd" params="a:u64,b:u64" returns="u64"><while test="b != 0" max="16"><let name="r" value="a%b"/><set name="a" value="b"/><set name="b" value="r"/></while><return value="a"/></function>',
    "lookup_scaled":'<function name="lookup_scaled" params="index:u64,factor:u64" returns="u64"><array name="a" values="3,7,2,11"/><return value="a[index]*factor"/></function>',
}
PYTHON={
    "clamp":"def clamp(x, lo, hi):\n    return min(max(x, lo), hi)",
    "sum_to":"def sum_to(n):\n    return sum(range(1,n+1))",
    "digit_sum":"def digit_sum(n):\n    s=0\n    while n>0:\n        s+=n%10\n        n//=10\n    return s",
    "gcd":"def gcd(a,b):\n    while b:\n        a,b=b,a%b\n    return a",
    "lookup_scaled":"def lookup_scaled(index,factor):\n    return [3,7,2,11][index]*factor",
}


class CandidateContractTests(unittest.TestCase):
    def test_cases_are_independent_and_seeded(self):
        self.assertEqual(dict(cases("sum_to",1))[(32,)],528)
        self.assertEqual(dict(cases("gcd",1))[(12,18)],6)
        self.assertEqual(dict(cases("digit_sum",1))[(999999,)],54)
        self.assertEqual(dict(cases("clamp",1))[(11,1,10)],10)
        self.assertEqual(dict(cases("lookup_scaled",1))[(3,32)],352)
        self.assertEqual(cases("gcd",1),cases("gcd",1))
        self.assertNotEqual(cases("gcd",1),cases("gcd",2))

    def test_prompt_contains_no_oracle_or_reference_solution(self):
        for task in TASKS:
            plain=prompt(task,"htmlk",False)
            documented=prompt(task,"htmlk",True)
            self.assertTrue(documented.startswith(plain))
            self.assertIn("Compiler-derived grammar",documented)
            self.assertNotIn(HTMLK[task],documented)
            self.assertNotIn(PYTHON[task],prompt(task,"python",False))
            self.assertNotIn("expected",plain.lower())

    def test_python_rejects_out_of_contract_code(self):
        for src in ("import os\ndef sum_to(n): return n",
                    "def sum_to(n): return n.__class__",
                    "def sum_to(n): return eval('1')",
                    "def sum_to(x): return x",
                    "def sum_to(n):\n    def f(): return 1\n    return f()",
                    "def sum_to(n): return 1\nprint(1)",
                    "def sum_to(n): return 1\ndef sum_to(n): return 2"):
            with self.subTest(src=src),self.assertRaises(ContractError):
                python_contract(src,TASKS["sum_to"])

    def test_htmlk_wrong_signature_and_injected_entrypoint_fail(self):
        with self.assertRaises(ContractError):
            htmlk_source(HTMLK["sum_to"].replace("n:u64","n:u32"),TASKS["sum_to"],[(1,)])
        result=grade("sum_to","htmlk",HTMLK["sum_to"]+'<main><print value="0"/></main>',1)
        self.assertIn(result["status"],("compile_error","contract_error"))

    def test_no_sandbox_no_execution(self):
        with patch("scripts.eval_function_candidate.BWRAP",Path("/nonexistent/bwrap")):
            self.assertEqual(grade("sum_to","python",PYTHON["sum_to"],1)["status"],"infra_error")
            self.assertEqual(grade("sum_to","htmlk",HTMLK["sum_to"],1)["status"],"infra_error")

    def test_candidate_file_size_and_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            (p/"a").write_text("x")
            self.assertEqual(read_candidate(p/"a"),"x")
            (p/"b").symlink_to(p/"a")
            with self.assertRaises(OSError):
                read_candidate(p/"b")
            (p/"a").write_bytes(b"x"*8193)
            with self.assertRaises(ValueError):
                read_candidate(p/"a")


class ActualIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Source/contract tests remain in standard CI; actual isolation tests
        # explicitly skip if kernel namespace support is unavailable, and
        # the standalone field runner treats that as a failed evidence gate.
        with tempfile.TemporaryDirectory() as tmp:
            try:
                rc,out,err=isolated(Path(tmp),["/usr/bin/python3","-I","-c","print(42)"])
            except OSError as exc:
                raise unittest.SkipTest(str(exc))
            if (rc,out,err)!=(0,b"42\n",b""):
                raise unittest.SkipTest("namespace probe unsuccessful")

    def test_reference_solutions_and_wrong_outputs(self):
        for task in TASKS:
            for language,source in (("htmlk",HTMLK[task]),("python",PYTHON[task])):
                with self.subTest(task=task,language=language):
                    result=grade(task,language,source,627)
                    self.assertEqual(result["status"],"pass",result)
                    self.assertTrue(result["compile_ok"])
                    self.assertEqual(result["passed_cases"],result["case_count"])
        for language,source in (("htmlk",'<function name="sum_to" params="n:u64" returns="u64"><return value="0"/></function>'),
                                ("python","def sum_to(n): return 0")):
            result=grade("sum_to",language,source,627)
            self.assertEqual(result["status"],"wrong_output",result)
            self.assertEqual(result["passed_cases"],1)
            self.assertEqual(result["case_count"],33)

    def test_cpu_limit_and_no_host_namespace(self):
        result=grade("sum_to","python","def sum_to(n):\n    while True: pass\n    return 0",1)
        self.assertIn(result["status"],("timeout","runtime_error"),result)
        with tempfile.TemporaryDirectory() as tmp:
            code="import os; print(os.path.exists('/home/eun')); print(os.path.exists('/etc/shadow')); print(os.environ.get('HOME')); print(os.readlink('/proc/self/ns/net'))"
            rc,out,err=isolated(Path(tmp),["/usr/bin/python3","-I","-c",code])
            self.assertEqual(rc,0,err)
            self.assertEqual(out.splitlines()[:3],[b"False",b"False",b"None"])
            import os
            self.assertNotEqual(out.splitlines()[3].decode(),os.readlink("/proc/self/ns/net"))


if __name__=="__main__":
    unittest.main()
