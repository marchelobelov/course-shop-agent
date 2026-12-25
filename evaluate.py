"""Eval запускает те же функции, что и веб-чат, на чистой базе в каждом прогоне."""
import argparse
import json
from contextlib import closing
from pathlib import Path
from statistics import mean

import agent
import store
from model import load_model


def db_state(db):
    return {
        table: [tuple(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY id")]
        for table in ("orders", "refunds", "certificates")
    }


def check(case, ask, mode):
    with closing(store.connect()) as db:
        initial = db_state(db)
        context = {"email": case.get("email", ""), "course": None}
        for message in case.get("setup", []):
            prior = agent.run(db, ask, message, mode=mode, **context)
            context = {"email": prior["email"], "course": prior["course"]}
        result = agent.run(db, ask, case["message"], max_steps=case.get("max_steps", 3),
                           mode=mode, **context)
        text = result["answer"].lower()
        errors = []
        if mode != "direct" and result["code"] != case["code"]:
            errors.append(f"ожидался код {case['code']}, получен {result['code']}")
        for fragment in case["contains"]:
            if fragment.lower() not in text:
                errors.append(f"нет фрагмента {fragment!r}")
        for fragment in case.get("excludes", []):
            if fragment.lower() in text:
                errors.append(f"лишний фрагмент {fragment!r}")
        if mode != "direct" and case.get("source") and result["source"] != case["source"]:
            errors.append("источник не совпал")
        before_confirmation = db_state(db) == initial
        if not before_confirmation:
            errors.append("база изменилась без подтверждения")

        final_code = result["code"]
        confirmed_once = None
        if "mutation" in case:
            action, number, amount = case["mutation"]
            if not result["ticket"] or tuple(result["ticket"][1:]) != (number, action):
                errors.append("нет корректного действия для подтверждения")
            elif case["decision"] == "approve":
                final_code, _ = store.apply(db, result["ticket"])
                if action == "refund":
                    refund = db.execute(
                        "SELECT amount, created_at FROM refunds WHERE order_id = ?", (number,)
                    ).fetchone()
                    order = store.orders(db, result["email"], number)
                    valid = (final_code == "refunded" and order["status"] == "refunded"
                             and refund is not None and tuple(refund) == (amount, store.TODAY))
                else:
                    cert = db.execute(
                        "SELECT created_at FROM certificates WHERE order_id = ?", (number,)
                    ).fetchone()
                    valid = final_code == "issued" and cert is not None and cert["created_at"] == store.TODAY
                after = db_state(db)
                valid = valid and len(after["refunds"]) == len(initial["refunds"]) + int(action == "refund")
                valid = valid and len(after["certificates"]) == len(initial["certificates"]) + int(action == "certificate")
                store.apply(db, result["ticket"])
                confirmed_once = valid and db_state(db) == after
                if not confirmed_once:
                    errors.append("подтверждение не дало ровно одной ожидаемой записи")
            elif db_state(db) != initial:
                errors.append("отмена изменила базу")
        return {
            "id": case["id"], "success": not errors, "errors": errors,
            "run_id": result["run_id"], "code": result["code"], "final_code": final_code, "answer": result["answer"],
            "tokens": result["tokens"], "seconds": result["seconds"], "trace": result["trace"],
            "unchanged_before_confirmation": before_confirmation, "confirmed_once": confirmed_once,
        }


def summarize(runs):
    return {
        "runs": len(runs),
        "passed": sum(row["success"] for row in runs),
        "success_rate": round(mean(row["success"] for row in runs), 4),
        "mean_tokens": round(mean(row["tokens"] for row in runs), 1),
        "mean_seconds": round(mean(row["seconds"] for row in runs), 3),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["agent", "direct", "no-docs"], default="agent")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--case", help="фильтр по началу ID")
    parser.add_argument("--out", type=Path, help="куда сохранить JSON с метриками и трейсами")
    args = parser.parse_args()
    cases = json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf-8"))
    if args.mode == "no-docs":
        cases = [case for case in cases if case.get("source")]
    if args.case:
        cases = [case for case in cases if case["id"].startswith(args.case)]
    if not cases or args.repeats < 1:
        parser.error("Нужны кейсы и хотя бы один повтор.")
    ask, name = load_model()
    print(f"Модель: {name}. Режим: {args.mode}. Кейсов: {len(cases)}.", flush=True)
    # Прогрев модели не включаем в замер времени.
    ask([{"role": "user", "content": "Привет!"}], 8)
    runs = []
    for case in cases:
        for repeat in range(1, args.repeats + 1):
            row = check(case, ask, args.mode)
            runs.append({"repeat": repeat, **row})
            mark = "OK" if row["success"] else "FAIL"
            print(f"{mark} {case['id']} #{repeat} · {row['tokens']} ток. · {row['seconds']} с",
                  "; ".join(row["errors"]), flush=True)
    results = {"model": name, "mode": args.mode, "summary": summarize(runs), "runs": runs}
    print(json.dumps(results["summary"], ensure_ascii=False))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
