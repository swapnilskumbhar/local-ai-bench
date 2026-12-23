#!/bin/bash
# Start the browser and speech services, then run each model on the tests.
#   ./start.sh qwen/qwen4-35b-a3b                   all five tests
#   TASKS="game solar" ./start.sh qwen/qwen4-35b-a3b
# It unloads whatever LM Studio has loaded, and unloads the model again at the end.
cd "$(dirname "$0")" || exit 1
[ $# -gt 0 ] || { sed -n '2,5p' "$0"; exit 1; }
export TASKS="${TASKS:-webexplainer game webapp dashboard solar}"
L=~/.lmstudio/bin/lms; PIDS=(); mkdir -p runs cache
trap '[ ${#PIDS[@]} -gt 0 ] && kill "${PIDS[@]}" 2>/dev/null; $L unload --all >/dev/null 2>&1' EXIT

up() { curl -s -o /dev/null -m 3 "http://127.0.0.1:$1/"; }
serve() {   # serve PORT LOG COMMAND...
  local port=$1 log=$2; shift 2
  if up "$port"; then echo "Port $port is already in use."; exit 1; fi
  "$@" >"cache/$log" 2>&1 & PIDS+=($!)
  for _ in $(seq 180); do up "$port" && return; kill -0 "${PIDS[${#PIDS[@]}-1]}" 2>/dev/null || break; sleep 1; done
  echo "The service on port $port did not start:"; tail -5 "cache/$log"; exit 1
}
serve 8803 browser.log .venv-rec/bin/python browser.py serve
case " $TASKS " in *" webexplainer "*) serve 8802 tts.log .venv-tts/bin/python services/tts_server.py;; esac
up 1235 || $L server start --port 1235 || exit 1
./pipeline.sh "$@"
