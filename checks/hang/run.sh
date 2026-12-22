#!/bin/bash
# run.sh [case ...]: the hang check. No argument: every case, two at a time (about 25 s). Run in the project environment
# (direnv exec . checks/hang/run.sh).
cd "$(dirname "$0")"; export PYTHONDONTWRITEBYTECODE=1
[ $# -gt 0 ] && exec python hang.py "$@"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
C=$(python hang.py --list) || exit 1
xargs -P 2 -I{} sh -c 'python hang.py {} > "$0/{}" 2>&1 || touch "$0/{}.bad"' "$T" <<< "$C"
for c in $C; do grep -v 'as expected$' "$T/$c"; done
N=$(wc -w <<< "$C"); B=$(find "$T" -name '*.bad' | wc -l); echo; echo "$((N - B))/$N as expected"; [ "$B" = 0 ]
