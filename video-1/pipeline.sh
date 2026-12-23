#!/bin/bash
# Run each model on both tests, one model in memory at a time.  pipeline.sh MODEL...
cd "$(dirname "$0")"; L=~/.lmstudio/bin/lms
for M in "$@"; do
  echo "##### $M $(date +%H:%M:%S)"; $L unload --all >/dev/null 2>&1; sleep 5
  $L load "$M" -c 65536 --parallel 1 -y >cache/load.log 2>&1 || { echo "LOAD FAILED"; tail -c 600 cache/load.log; continue; }
  $L ps | grep "$M"; memory_pressure | tail -1
  curl -s -m 120 http://127.0.0.1:1235/v1/chat/completions -H 'content-type: application/json' -d "{\"model\":\"$M\",\"max_tokens\":50,\"messages\":[{\"role\":\"user\",\"content\":\"Say hi\"}]}" | cut -c1-200; echo
  for t in ${TASKS:-explainer game}; do echo "======= $t $(date +%H:%M:%S)"; python3.11 runner.py --task $t --model "$M" 2>&1; done
done
echo "ALL DONE $(date +%H:%M:%S)"
