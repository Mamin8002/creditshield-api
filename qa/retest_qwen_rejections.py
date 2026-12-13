#!/usr/bin/env python3
"""Re-run previously rejected real-Qwen profile cases after auditor/prompt fixes."""
from __future__ import annotations
import json, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from model import RiskModel
from consultation import profile_facts, consult
from narrator import QwenNarrator
from main import MODEL_PATH, QWEN_PATH

REPORT=ROOT/"reports/real_responses_100.json"
OUT=ROOT/"reports/real_responses_retest.json"

def main():
    report=json.loads(REPORT.read_text(encoding="utf-8"))
    rejected=[item for item in report["results"] if item.get("qwen_audit",{}).get("fallback_used")]
    model=RiskModel(MODEL_PATH)
    narrator=QwenNarrator(QWEN_PATH)
    started=time.perf_counter(); narrator.load(); load_seconds=time.perf_counter()-started
    retests=[]
    for item in rejected:
        features=item["input_features"]
        prediction=model.predict(features)
        facts=profile_facts(features,prediction)[:1]
        drafts=[]; original=narrator._generate
        def capture(messages,max_tokens=300):
            raw=original(messages,max_tokens=max_tokens); drafts.append(raw); return raw
        narrator._generate=capture
        start=time.perf_counter()
        answer=consult(facts,[],narrator,mode="full") if facts else "В анкете недостаточно корректных сведений для пояснения."
        elapsed=time.perf_counter()-start
        narrator._generate=original
        retests.append({
            "case_id":item["case_id"],"category":item["category"],
            "input_features":features,"selected_factor":facts[0] if facts else None,
            "qwen_drafts":drafts,"qwen_audit":dict(narrator.last_audit),
            "generation_metrics":dict(narrator.last_generation_metrics),
            "elapsed_seconds":round(elapsed,2),"final_answer":answer,
        })
        print(f"{item['case_id']} accepted={narrator.last_audit.get('accepted')} fallback={narrator.last_audit.get('fallback_used')} sec={elapsed:.2f}",flush=True)
    result={
        "model":"CatBoost + Qwen3-1.7B-Q4_K_M.gguf",
        "retested_cases":len(retests),
        "accepted":sum(bool(x["qwen_audit"].get("accepted")) for x in retests),
        "fallbacks":sum(bool(x["qwen_audit"].get("fallback_used")) for x in retests),
        "load_seconds":round(load_seconds,2),
        "mean_generation_seconds":round(sum(x["generation_metrics"].get("inference_seconds",0) for x in retests)/max(1,sum(bool(x["qwen_drafts"]) for x in retests)),2),
        "results":retests,
    }
    OUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in result.items() if k!="results"},ensure_ascii=False),flush=True)

if __name__=="__main__": main()
