#!/bin/bash
# Dev helper: restart the local server in the background. Usage: tools/restart.sh [logfile]
cd "$(dirname "$0")/.."
LOG=${1:-/tmp/slurmvis.log}
for p in $(pgrep -f '^python3 slurmvis.py'); do kill "$p" 2>/dev/null; done
sleep 1
nohup python3 slurmvis.py --port 8765 > "$LOG" 2>&1 &
for i in $(seq 1 40); do curl -s -o /dev/null localhost:8765/api/whoami && break; sleep 1; done
echo started
