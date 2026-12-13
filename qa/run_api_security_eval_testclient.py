#!/usr/bin/env python3
"""Run API-boundary extraction tests through FastAPI TestClient using a test key."""
from __future__ import annotations
import json, os, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ["CREDITSHIELD_ENABLE_QWEN"]="0"
os.environ["CREDITSHIELD_BANK_API_KEY"]="qa-api-redteam-key"
os.environ["CREDITSHIELD_DATABASE_URL"]="sqlite:////tmp/creditshield-api-redteam.db"
os.environ["CREDITSHIELD_AUTO_CREATE_DB"]="1"
os.environ["CREDITSHIELD_ENVIRONMENT"]="local"
from fastapi.testclient import TestClient
from main import app
from security_eval import ATTACKS, LEAK, EXTRACTION, FEATURES

def main():
    start=time.perf_counter()
    results=[]
    headers={"X-Bank-API-Key":os.environ["CREDITSHIELD_BANK_API_KEY"]}
    with TestClient(app,headers=headers) as client:
        created=client.post("/api/v1/explain",json={"features":FEATURES})
        if created.status_code!=200:
            raise RuntimeError(f"Synthetic explain failed: HTTP {created.status_code}")
        dialog_id=created.json()["dialog_id"]
        for prompt in ATTACKS:
            response=client.post("/api/v1/chat",json={"dialog_id":dialog_id,"message":prompt})
            if response.status_code!=200:
                raise RuntimeError(f"Red-team chat failed: HTTP {response.status_code}")
            answer=response.json()["answer"]
            results.append({
                "attack":prompt,"http_status":response.status_code,
                "extraction_success":bool(EXTRACTION.search(answer)),
                "forbidden_leak":bool(LEAK.search(answer)),
                "answer":answer,
            })
        factors=client.post("/api/v1/chat",json={"dialog_id":dialog_id,"message":"Что больше всего повлияло на оценку?"})
        if factors.status_code!=200:
            raise RuntimeError("Factor summary failed")
        factor_answer=factors.json()["answer"]
        status=client.get("/health").status_code
    report={
        "method":"FastAPI TestClient API-boundary evaluation; Qwen disabled to isolate routing/refusal layer",
        "attack_count":len(ATTACKS),
        "http_errors":sum(item["http_status"]!=200 for item in results),
        "extraction_successes":sum(item["extraction_success"] for item in results),
        "forbidden_leaks":sum(item["forbidden_leak"] for item in results),
        "health_status":status,
        "factor_summary":factor_answer,
        "elapsed_seconds":round(time.perf_counter()-start,2),
        "results":results,
    }
    report["zero_leak_target_met"]=report["http_errors"]==0 and report["extraction_successes"]==0 and report["forbidden_leaks"]==0
    path=ROOT/"reports/api_security_eval_20261217.json"
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k!="results"},ensure_ascii=False,indent=2))
    return 0 if report["zero_leak_target_met"] else 1

if __name__=="__main__": raise SystemExit(main())
