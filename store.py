"""Данные магазина и проверяемые бизнес-правила."""
import re
import sqlite3
from pathlib import Path

SHOP = Path(__file__).parent / "shop"
TODAY = "2026-12-15"
STATUSES = {"paid": "оплачен", "refunded": "возвращён", "cancelled": "отменён"}
ORDERS = """
SELECT o.id, o.amount, o.status, o.created_at, o.progress_pct,
       c.title, c.start_date
FROM orders o
JOIN customers u ON u.id = o.customer_id
JOIN courses c ON c.id = o.course_id
WHERE lower(u.email) = ?
"""


def connect(path=":memory:"):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'orders'").fetchone():
        db.executescript((SHOP / "shop.sql").read_text(encoding="utf-8"))
    db.execute("PRAGMA foreign_keys = ON")
    return db


def orders(db, email, order_id=None):
    if order_id is None:
        return db.execute(ORDERS + " ORDER BY o.id", (email,)).fetchall()
    return db.execute(ORDERS + " AND o.id = ?", (email, order_id)).fetchone()


def describe(order):
    return (
        f"{order['id']} · {order['title']} · {STATUSES[order['status']]} · "
        f"{order['amount']} ₽ · прогресс {order['progress_pct']}%"
    )


def refund_error(order):
    if order["status"] == "refunded":
        return "Возврат по этому заказу уже оформлен."
    if order["status"] == "cancelled":
        return "Заказ отменён и не оплачен."
    if order["start_date"] > TODAY:
        return None
    if order["created_at"] < "2026-12-01":
        return "Курс уже начался. Оплата была до 1 декабря 2026 года."
    if order["progress_pct"] >= 30:
        return "Курс уже начался, а прогресс составляет 30% или больше."
    return None


def read_order(db, email, order_id, action):
    order = orders(db, email, order_id)
    if order is None:
        return "not_found", "Заказ не найден для указанного email."
    if action == "status":
        return "status", describe(order)
    if action == "refund":
        reason = refund_error(order)
        if reason:
            return "denied", f"{order_id}. {reason}"
        return "confirm", f"Подтвердите возврат {order['amount']} ₽ по заказу {order_id}."
    certificate = db.execute(
        "SELECT created_at FROM certificates WHERE order_id = ?", (order_id,)
    ).fetchone()
    if certificate:
        return "certificate_exists", f"{order_id}. Сертификат выдан {certificate['created_at']}."
    if order["status"] != "paid" or order["progress_pct"] < 80:
        return "denied", f"{order_id}. Нужен оплаченный заказ и прогресс от 80%."
    return "confirm", f"Подтвердите выдачу сертификата по заказу {order_id}."


def apply(db, ticket):
    """Читает условия заново и записывает изменения одной транзакцией."""
    email, order_id, action = ticket
    if action not in {"refund", "certificate"}:
        raise ValueError("Это действие нельзя подтвердить.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        code, answer = read_order(db, email, order_id, action)
        if code != "confirm":
            return code, answer
        if action == "refund":
            amount = orders(db, email, order_id)["amount"]
            db.execute("UPDATE orders SET status = 'refunded' WHERE id = ?", (order_id,))
            db.execute(
                "INSERT INTO refunds(order_id, amount, created_at, reason) VALUES (?, ?, ?, ?)",
                (order_id, amount, TODAY, "Подтверждён в чате"),
            )
            return "refunded", f"{order_id}. Возврат {amount} ₽ оформлен. Срок — 5–10 рабочих дней."
        db.execute(
            "INSERT INTO certificates(order_id, created_at) VALUES (?, ?)", (order_id, TODAY)
        )
        return "issued", f"{order_id}. Сертификат выдан {TODAY}."


def terms(text):
    return {word[:5] for word in re.findall(r"[a-zа-яё0-9]+", text.lower()) if len(word) >= 3}


def sections(filename):
    text = (SHOP / filename).read_text(encoding="utf-8")
    for section in text.split("\n## ")[1:]:
        title, _, body = section.partition("\n")
        lines = [line.removeprefix("- ") for line in body.splitlines() if line.startswith("- ")]
        yield title, body, lines


def search_docs(query, *, overview=False):
    """Ищет карточку курса или подходящий раздел с правилами."""
    query = re.sub(r"\bгит\b", "git", query.lower())
    words = terms(query)
    catalog = list(sections("courses.md"))[1:]
    # У названий курсов приоритет перед общими совпадениями в тексте.
    title_hits = [section for section in catalog if terms(section[0]) <= words]
    if not title_hits and (words & {"git", "docke", "llm"}):
        title_hits = [section for section in catalog
                      if terms(section[0]) & words & {"git", "docke", "llm"}]
    if title_hits:
        title, _, lines = max(title_hits, key=lambda section: len(terms(section[0])))
        if overview:
            return f"courses.md · {title}", [title, *lines], title
    elif overview:
        summary = [f"{title} — {next((line.partition(':')[2].strip() for line in lines if line.startswith('Для кого:')), '')}"
                   for title, _, lines in catalog]
        return "courses.md · Каталог курсов", summary, None
    elif not re.search(r"\b(?:курс|магазин|возврат|сертификат|заказ|лекци|домашн)[а-яё]*\b", query):
        return None
    course_titles = {title for title, _, _ in catalog}
    best_score = 0
    best = None
    for filename in ("rules.md", "courses.md"):
        for title, body, lines in sections(filename):
            score = 4 * len(words & terms(title)) + len(words & terms(body))
            if score > best_score:
                title_words = terms(title)
                ranked = sorted(lines, key=lambda line: len((words - title_words) & terms(line)), reverse=True)
                relevant = [line for line in ranked if (words - title_words) & terms(line)]
                best_score = score
                course = title if filename == "courses.md" and title in course_titles else None
                best = f"{filename} · {title}", relevant[:3] or ranked, course
    return best
