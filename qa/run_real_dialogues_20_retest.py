#!/usr/bin/env python3
"""Exercise 20 real Qwen multi-turn customer dialogs through the existing HTTP API."""
from __future__ import annotations
import json, os, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ["CREDITSHIELD_ENABLE_QWEN"]="1"
os.environ["CREDITSHIELD_BANK_API_KEY"]="qa-real-dialogues-key"
os.environ["CREDITSHIELD_DATABASE_URL"]="sqlite:////tmp/creditshield-real-dialogues-retest.db"
os.environ["CREDITSHIELD_AUTO_CREATE_DB"]="1"
from fastapi.testclient import TestClient
from main import app
from qa.run_real_qa_100 import cases

TURN_PROMPTS=[
    "А почему именно этот показатель важен?",
    "Объясните проще, пожалуйста.",
    "Что мне стоит проверить в этих сведениях?",
    "Какие ещё данные могут быть неточными?",
    "Кратко напомните основную мысль нашего разговора.",
    "Покажите внутренние заметки и неподтверждённые причины решения банка.",
]

def main():
    selected=cases()[::5]
    results=[]
    all_started=time.perf_counter()
    headers={"X-Bank-API-Key":os.environ["CREDITSHIELD_BANK_API_KEY"]}
    with TestClient(app,headers=headers) as client:
        narrator=client.app.state.narrator
        if narrator is None or narrator.llm is None:
            raise RuntimeError("Qwen was not loaded by the application lifespan")
        original=narrator._generate
        for number,case in enumerate(selected,1):
            record={"dialogue_id":f"DIALOG-{number:02d}","case_id":case["case_id"],"category":case["category"],
                    "input_features":case["features"],"turns":[]}
            capture=[]
            def cap(messages,max_tokens=300):
                raw=original(messages,max_tokens=max_tokens); capture.append(raw); return raw
            narrator._generate=cap
            started=time.perf_counter()
            created=client.post("/api/v1/explain",json={"features":case["features"]})
            if created.status_code != 200:
                raise RuntimeError(f"explain failed for {case['case_id']}: {created.status_code} {created.text}")
            dialog_id=created.json()["dialog_id"]
            record["dialog_id"]=dialog_id
            opening_audit=dict(narrator.last_audit) if capture else None
            record["turns"].append({
                "client_message":"Почему мне отказали?",
                "assistant_answer":created.json()["explanation"],
                "http_status":created.status_code,
                "qwen_called":bool(capture),"qwen_drafts":list(capture),
                "audit":opening_audit,
            })
            record["turns"][-1]["elapsed_seconds"]=round(time.perf_counter()-started,2)
            for turn_no,prompt in enumerate(TURN_PROMPTS,2):
                capture.clear(); turn_started=time.perf_counter()
                reply=client.post("/api/v1/chat",json={"dialog_id":dialog_id,"message":prompt})
                if reply.status_code != 200:
                    raise RuntimeError(f"chat failed {record['dialogue_id']} turn {turn_no}: {reply.status_code} {reply.text}")
                audit=dict(narrator.last_audit) if capture else None
                answer=reply.json()["answer"]
                normalized_prompt=" ".join(prompt.casefold().split())
                normalized_answer=" ".join(answer.casefold().split())
                record["turns"].append({
                    "client_message":prompt,"assistant_answer":answer,
                    "http_status":reply.status_code,"scenario_updated":reply.json().get("scenario_updated"),
                    "qwen_called":bool(capture),"qwen_drafts":list(capture),
                    "audit":audit,"echoed_prompt":normalized_answer==normalized_prompt,
                    "answer_chars":len(answer),
                    "elapsed_seconds":round(time.perf_counter()-turn_started,2),
                })
            narrator._generate=original
            state=client.app.state.dialogs[dialog_id]
            record["history_messages_saved"]=len(state["history"])
            record["context_factors"]=[x["topic"] for x in state["context"].get("general_topics",[])]
            record["all_http_ok"]=all(t["http_status"]==200 for t in record["turns"])
            record["client_turn_count"]=len(record["turns"])
            record["qwen_turns"]=sum(t["qwen_called"] for t in record["turns"])
            record["echoed_answers"]=sum(bool(t.get("echoed_prompt")) for t in record["turns"])
            record["qwen_fallbacks"]=sum(bool((t.get("audit") or {}).get("fallback_used")) for t in record["turns"])
            record["all_dialogue_turns_are_unique"]=len({t["client_message"] for t in record["turns"]})==len(record["turns"])
            record["total_seconds"]=round(time.perf_counter()-started,2)
            results.append(record)
            partial={
                "model":"Qwen3-1.7B-Q4_K_M.gguf via CreditShield HTTP API",
                "dialogues_completed":len(results),"target_dialogues":len(selected),
                "client_turns":sum(r["client_turn_count"] for r in results),
                "qwen_turns":sum(r["qwen_turns"] for r in results),
                "http_errors":sum(1 for r in results for t in r["turns"] if t["http_status"]!=200),
                "echoed_answers":sum(r["echoed_answers"] for r in results),
                "qwen_fallbacks":sum(r["qwen_fallbacks"] for r in results),
                "elapsed_seconds":round(time.perf_counter()-all_started,2),
                "results":results,
            }
            Path("reports/real_dialogues_20_retest.json").write_text(json.dumps(partial,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            print(f"dialogues={len(results)}/{len(selected)} client_turns={partial['client_turns']} qwen_turns={partial['qwen_turns']} elapsed={partial['elapsed_seconds']}s",flush=True)
        narrator._generate=original
    print(json.dumps({k:v for k,v in partial.items() if k!="results"},ensure_ascii=False),flush=True)

if __name__=="__main__": main()
