"""Локальный веб-чат. SQLite хранит отдельную копию магазина для каждого чата."""
import logging
import os
import secrets
from contextlib import closing
from pathlib import Path
from threading import Lock
from time import perf_counter

from flask import Flask, abort, redirect, render_template, request, session, url_for

import agent
import store
from model import load_model

EXAMPLES = [
    "Покажи мои заказы. Мой email anna.belova@example.com",
    "Кто преподаватель курса «Docker и Kubernetes»?",
]


def create_app(ask, model_name, data_dir="runtime"):
    app = Flask(__name__)
    app.secret_key = os.getenv("APP_SECRET") or secrets.token_hex(32)
    app.config["MAX_CONTENT_LENGTH"] = 16_384
    data_dir = Path(data_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    chats = {}
    lock = Lock()  # одна локальная модель обслуживает по одному запросу

    @app.route("/", methods=["GET", "POST"])
    def chat():
        with lock:
            chat_id = session.get("chat_id")
            if chat_id not in chats:
                chat_id = secrets.token_hex(16)
                session["chat_id"] = chat_id
                chats[chat_id] = {"email": "", "course": None, "history": [], "pending": None,
                                  "csrf": secrets.token_hex(16)}
            current = chats[chat_id]
            history = current["history"]
            path = data_dir / f"{chat_id}.db"
            if request.method == "POST":
                if request.form.get("csrf") != current["csrf"]:
                    abort(400)
                operation = request.form.get("operation")
                if operation == "reset":
                    path.unlink(missing_ok=True)
                    del chats[chat_id]
                    session.clear()
                    return redirect(url_for("chat"))
                with closing(store.connect(path)) as db:
                    if operation == "message":
                        text = request.form.get("message", "").strip()
                        if not text or len(text) > 2000:
                            abort(400)
                        current["pending"] = None
                        history.append({"role": "user", "answer": text})
                        try:
                            result = agent.run(db, ask, text, current["email"], course=current["course"])
                        except (OSError, ValueError, RuntimeError) as error:
                            app.logger.warning("Agent error: %s", type(error).__name__)
                            history.append({"role": "assistant", "answer": "Модель недоступна. Проверьте запуск модели и повторите запрос."})
                        else:
                            current["email"] = result["email"]
                            current["course"] = result["course"]
                            if result["ticket"]:
                                current["pending"] = (secrets.token_hex(16), result["ticket"], result["run_id"])
                            history.append({"role": "assistant", **result})
                    elif operation in {"approve", "cancel"}:
                        pending = current["pending"]
                        if pending and request.form.get("pending") == pending[0]:
                            current["pending"] = None
                            started = perf_counter()
                            app.logger.info("[%s] подтверждение · %s", pending[2], operation)
                            if operation == "approve":
                                code, answer = store.apply(db, pending[1])
                                action = pending[1][2]
                            else:
                                code, answer = "cancelled", "Действие отменено. Запись в базе не изменилась."
                                action = "cancel"
                            elapsed = round(perf_counter() - started, 4)
                            step = {"step": 1, "action": action, "result": code}
                            if operation == "approve":
                                step.update(tool="store.apply", tool_seconds=elapsed)
                            app.logger.info("[%s] итог подтверждения · %s · %.4f с", pending[2], code, elapsed)
                            history.append({"role": "assistant", "answer": answer, "run_id": pending[2],
                                            "trace": [step], "tokens": 0, "seconds": elapsed})
                    else:
                        abort(400)
                return redirect(url_for("chat"))
            return render_template("chat.html", current=current, examples=EXAMPLES, model=model_name)

    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s",
                        datefmt="%H:%M:%S")
    print("Загружаю модель. Подождите появления адреса в терминале.", flush=True)
    ask, name = load_model()
    app = create_app(ask, name)
    app.run(host=os.getenv("AGENT_HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")),
            threaded=False)
