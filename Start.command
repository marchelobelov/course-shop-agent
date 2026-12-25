#!/bin/bash
set -e
cd "$(dirname "$0")"

url="http://127.0.0.1:8000/"
if curl -fsS --max-time 2 "$url" | grep -q '<title>Поддержка магазина курсов</title>'; then
    open "$url"
    exit
fi
if [[ ! -x .venv/bin/python ]]; then
    echo "Сначала установите зависимости по README.md."
    exit 1
fi
(
    for ((attempt=0; attempt<60; attempt++)); do
        if curl -fsS --max-time 1 "$url" | grep -q '<title>Поддержка магазина курсов</title>'; then
            open "$url"
            exit
        fi
        sleep 1
    done
) 2>/dev/null &
exec .venv/bin/python app.py
