#!/usr/bin/env bash
# Restart the UI server in the background (development helper).
cd "$(dirname "$(readlink -f "$0")")" || exit 1
PORT="${1:-8765}"
PID=$(ss -ltnpH "sport = :$PORT" 2>/dev/null | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2)
[ -n "$PID" ] && kill "$PID" && sleep 1
mkdir -p logs
setsid nohup python3 app.py --port "$PORT" > logs/server.log 2>&1 &
sleep 2
ss -ltnH "sport = :$PORT" | grep -q . && echo "server up on $PORT" || { echo "server failed"; tail -5 logs/server.log; }
