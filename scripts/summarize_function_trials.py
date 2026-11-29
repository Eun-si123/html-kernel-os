#!/usr/bin/env python3
"""Summarize observed attempt records against a frozen trial plan (no API calls)."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

if __package__:
    from .eval_function_candidate import TASKS
else:
    from eval_function_candidate import TASKS

STATUSES={"pass","wrong_output","compile_error","contract_error","runtime_error",
          "timeout","infra_error","provider_error"}
LANGUAGES={"htmlk","python"}
CONDITIONS={"plain","documented"}


def summarize(plan, rows):
    groups={}
    for group in plan["groups"]:
        key=(group["model"],group["language"],group["condition"])
        count=group["trials"]
        if not isinstance(key[0],str) or not key[0] or key[1] not in LANGUAGES or key[2] not in CONDITIONS or type(count) is not int or not 1<=count<=100 or key in groups:
            raise ValueError("invalid or duplicate planned group")
        groups[key]=count
    if not groups:
        raise ValueError("empty trial plan")
    attempts=defaultdict(dict)
    for row in rows:
        key=(row["model"],row["language"],row["condition"])
        task,trial,attempt=row["task"],row["trial"],row["attempt"]
        if key not in groups or task not in TASKS or type(trial) is not int or not 1<=trial<=groups[key] or type(attempt) is not int or not 1<=attempt<=10:
            raise ValueError("attempt outside plan")
        run=attempts[key+(task,trial)]
        if attempt in run:
            raise ValueError("duplicate attempt")
        if row["status"] not in STATUSES or (row.get("compile_ok") is not None and type(row["compile_ok"]) is not bool):
            raise ValueError("invalid outcome")
        if row["status"]=="pass" and row.get("compile_ok") is not True:
            raise ValueError("pass without compiler proof")
        for name in ("output_tokens","generation_ms"):
            value=row.get(name)
            if value is not None and (type(value) is not int or value<0):
                raise ValueError("invalid metric")
        run[attempt]=row
    result=[]
    for key,count in groups.items():
        planned=count*len(TASKS)
        first_pass=final_pass=first_compile=started=provider_errors=infra_errors=0
        retries=token_sum=token_records=latency_sum=latency_records=total_attempts=0
        for task in TASKS:
            for trial in range(1,count+1):
                run=attempts.get(key+(task,trial),{})
                if not run:
                    continue
                if sorted(run)!=list(range(1,len(run)+1)):
                    raise ValueError("noncontiguous attempt sequence")
                ordered=[run[i] for i in range(1,len(run)+1)]
                if any(r["status"]=="pass" for r in ordered[:-1]):
                    raise ValueError("attempt after success")
                started+=1
                first_pass+=ordered[0]["status"]=="pass"
                first_compile+=ordered[0].get("compile_ok") is True
                final_pass+=ordered[-1]["status"]=="pass"
                retries+=len(ordered)-1
                for r in ordered:
                    total_attempts+=1
                    provider_errors+=r["status"]=="provider_error"
                    infra_errors+=r["status"]=="infra_error"
                    if r.get("output_tokens") is not None:
                        token_sum+=r["output_tokens"];token_records+=1
                    if r.get("generation_ms") is not None:
                        latency_sum+=r["generation_ms"];latency_records+=1
        result.append({"model":key[0],"language":key[1],"condition":key[2],
                       "planned":planned,"started":started,"missing":planned-started,
                       "first_compile":first_compile,"first_pass":first_pass,"final_pass":final_pass,
                       "first_pass_rate_all_planned":first_pass/planned,
                       "final_pass_rate_all_planned":final_pass/planned,
                       "attempts":total_attempts,"retries":retries,"provider_errors":provider_errors,
                       "infra_errors":infra_errors,"output_tokens_sum":token_sum if token_records else None,
                       "output_tokens_records":token_records,"generation_ms_sum":latency_sum if latency_records else None,
                       "generation_ms_records":latency_records})
    return {"schema_version":1,"groups":result}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--plan",type=Path,required=True)
    p.add_argument("--records",type=Path,required=True)
    a=p.parse_args()
    try:
        plan=json.loads(a.plan.read_text())
        rows=[json.loads(line) for line in a.records.read_text().splitlines() if line.strip()]
        result=summarize(plan,rows)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        p.error(str(exc))
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
