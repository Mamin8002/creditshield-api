#!/usr/bin/env python3
"""Run 100 real local CatBoost + Qwen explanation tests on synthetic profiles."""
from __future__ import annotations
import json, time, resource, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from model import RiskModel
from consultation import profile_facts, consult
from narrator import QwenNarrator
from main import MODEL_PATH, QWEN_PATH

BASES = [
 ("high_limit", .95,0,.25,5200,3,0,1,0,1),
 ("low_limit", .05,0,.25,5200,3,0,1,0,1),
 ("medium_limit", .45,0,.35,6200,5,0,1,0,1),
 ("single_30_59", .25,1,.25,6200,5,0,1,0,1),
 ("multiple_30_59", .35,3,.50,4500,8,0,2,1,2),
 ("single_60_89", .30,0,.45,5000,5,0,1,1,1),
 ("single_90_plus", .40,1,.70,4100,7,1,2,0,1),
 ("multi_delinquency", .78,2,.95,4800,10,1,3,2,2),
 ("high_debt_ratio", .30,0,1.80,5200,8,0,1,0,1),
 ("low_debt_ratio", .20,0,.08,9200,2,0,0,0,0),
 ("low_income", .40,0,.65,900,5,0,1,0,1),
 ("missing_income", .40,1,.65,None,5,0,1,0,1),
 ("many_open_loans", .20,0,.50,6500,18,0,3,0,1),
 ("few_open_loans", .20,0,.10,9000,1,0,0,0,0),
 ("real_estate_loans", .40,0,.85,7200,8,0,7,0,1),
 ("multiple_factors", .90,2,.95,3900,12,1,3,1,2),
 ("clean_payment_history", .25,0,.20,7800,4,0,1,0,1),
 ("unknown_delinquency_sentinels", .35,96,.45,5800,6,98,2,98,1),
 ("high_income", .55,0,.40,18000,7,0,2,0,2),
 ("many_dependents", .30,0,.55,6200,6,0,1,0,6),
]
KEYS = ["RevolvingUtilizationOfUnsecuredLines","NumberOfTime30-59DaysPastDueNotWorse","DebtRatio","MonthlyIncome","NumberOfOpenCreditLinesAndLoans","NumberOfTimes90DaysLate","NumberRealEstateLoansOrLines","NumberOfTime60-89DaysPastDueNotWorse","NumberOfDependents"]

def cases():
    out=[]
    for category, *values in BASES:
        for variant in range(5):
            v=list(values)
            # Five distinct nearby profiles per category, without changing its core test condition.
            v[0] = max(0.0, min(1.0, float(v[0]) + (variant-2)*.012))
            if v[1] not in (96,98): v[1] = max(0, int(v[1]) + (1 if variant == 4 and v[1] > 0 else 0))
            if v[2] is not None: v[2] = max(0.0, float(v[2]) + (variant-2)*.015)
            if v[3] is not None: v[3] = float(v[3]) + (variant-2)*100
            v[4] = max(0, int(v[4]) + (variant % 2))
            v[5] = int(v[5]) if v[5] in (96,98) else max(0,int(v[5]))
            v[6] = max(0, int(v[6]))
            v[7] = int(v[7]) if v[7] in (96,98) else max(0,int(v[7]))
            v[8] = max(0,int(v[8]))
            profile=dict(zip(KEYS,v))
            out.append({"case_id":f"QA-{len(out)+1:03d}","category":category,"variant":variant+1,"features":profile})
    return out

def main():
    model=RiskModel(MODEL_PATH)
    narrator=QwenNarrator(QWEN_PATH)
    t0=time.perf_counter(); narrator.load(); load_s=time.perf_counter()-t0
    try:
        import psutil
        rss_mb=round(psutil.Process().memory_info().rss/1024/1024,1)
    except Exception:
        rss_mb=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,1)
    output=Path("reports/real_responses_100.json")
    output=Path("reports/real_responses_100.json")
    prior=[]
    if output.exists():
        try:
            saved=json.loads(output.read_text(encoding="utf-8"))
            prior=list(saved.get("results", []))
        except Exception:
            prior=[]
    results=prior
    started=time.perf_counter()
    all_cases=cases()
    for index, case in enumerate(all_cases[len(prior):],len(prior)+1):
        p=model.predict(case["features"])
        facts=profile_facts(case["features"],p)
        selected=facts[:1]
        raw_drafts=[]
        original_generate=narrator._generate
        def capture_generate(messages,max_tokens=300):
            raw=original_generate(messages,max_tokens=max_tokens)
            raw_drafts.append(raw)
            return raw
        narrator._generate=capture_generate
        if selected:
            answer=consult(selected,[],narrator,mode="full")
            audit=dict(narrator.last_audit)
            metrics=dict(narrator.last_generation_metrics)
            generated=bool(raw_drafts)
        else:
            answer="В анкете недостаточно корректных сведений, чтобы выделить фактор для пояснения. Проверьте исходные данные."
            audit={"accepted":False,"fallback_used":True,"reason":"no_customer_safe_factor"}
            metrics={}; generated=False
        results.append({
            "case_id":case["case_id"],"category":case["category"],"variant":case["variant"],
            "input_features":case["features"],
            "model_probability":p["probability"],
            "selected_factor":selected[0] if selected else None,
            "qwen_called":generated,"qwen_drafts":raw_drafts,"qwen_audit":audit,"generation_metrics":metrics,
            "final_answer":answer,
        })
        narrator._generate=original_generate
        if index % 5 == 0 or index == len(all_cases):
            partial={
                "model":"CatBoost + Qwen3-1.7B-Q4_K_M.gguf",
                "case_count":len(results),"target_case_count":len(all_cases),
                "qwen_calls":sum(r["qwen_called"] for r in results),
                "qwen_accepts":sum(bool(r["qwen_audit"].get("accepted")) for r in results),
                "fallbacks":sum(bool(r["qwen_audit"].get("fallback_used")) for r in results),
                "load_seconds":round(load_s,2),"rss_after_load_mb":rss_mb,
                "elapsed_seconds":round(time.perf_counter()-started,2),
                "results":results,
            }
            output.write_text(json.dumps(partial,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            print(f"{index}/{len(all_cases)} qwen={partial['qwen_calls']} accepted={partial['qwen_accepts']} fallback={partial['fallbacks']} elapsed={partial['elapsed_seconds']}s",flush=True)
    total=time.perf_counter()-started
    summary={
        "model":"CatBoost + Qwen3-1.7B-Q4_K_M.gguf",
        "case_count":len(results),"qwen_calls":sum(r["qwen_called"] for r in results),
        "qwen_accepts":sum(bool(r["qwen_audit"].get("accepted")) for r in results),
        "fallbacks":sum(bool(r["qwen_audit"].get("fallback_used")) for r in results),
        "load_seconds":round(load_s,2),"rss_after_load_mb":rss_mb,
        "elapsed_seconds":round(total,2),
        "mean_generation_seconds":round(sum(r["generation_metrics"].get("inference_seconds",0) for r in results)/max(1,sum(r["qwen_called"] for r in results)),2),
        "all_outputs_saved":True,"results":results,
    }
    output.write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in summary.items() if k!="results"},ensure_ascii=False),flush=True)

if __name__=="__main__": main()
