import unittest
from scripts.summarize_function_trials import summarize


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.group={"model":"synthetic-fixture-not-a-model","language":"htmlk","condition":"plain","trials":1}
        self.plan={"groups":[self.group]}
        self.base={k:v for k,v in self.group.items() if k!="trials"}

    def row(self,task,attempt,status,**extra):
        return dict(self.base,task=task,trial=1,attempt=attempt,status=status,**extra)

    def test_missing_failures_and_retries_stay_in_denominator(self):
        rows=[self.row("clamp",1,"wrong_output",compile_ok=True,output_tokens=20),
              self.row("clamp",2,"pass",compile_ok=True,output_tokens=15,generation_ms=100),
              self.row("sum_to",1,"pass",compile_ok=True),
              self.row("gcd",1,"provider_error"),
              self.row("digit_sum",1,"infra_error")]
        g=summarize(self.plan,rows)["groups"][0]
        for key,expected in {"planned":5,"started":4,"missing":1,"first_compile":2,
                             "first_pass":1,"final_pass":2,"attempts":5,"retries":1,
                             "provider_errors":1,"infra_errors":1,"output_tokens_sum":35,
                             "output_tokens_records":2,"generation_ms_records":1}.items():
            self.assertEqual(g[key],expected,key)
        self.assertEqual(g["first_pass_rate_all_planned"],.2)
        self.assertEqual(g["final_pass_rate_all_planned"],.4)

    def test_duplicate_gap_and_post_success_rejected(self):
        a=self.row("clamp",1,"pass",compile_ok=True)
        for rows in ([a,a],[self.row("clamp",2,"wrong_output")],[a,self.row("clamp",2,"wrong_output")],
                     [self.row("clamp",1,"pass")]):
            with self.assertRaises(ValueError):
                summarize(self.plan,rows)

    def test_zero_trials_observed_not_fake_token_measurement(self):
        g=summarize(self.plan,[])["groups"][0]
        self.assertEqual(g["missing"],5)
        self.assertIsNone(g["output_tokens_sum"])
        self.assertIsNone(g["generation_ms_sum"])
