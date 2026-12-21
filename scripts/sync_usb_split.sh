#!/bin/bash
# sync_usb_split -- copy a run's output/ to two USB drives: as many lanes as fit
# on the first drive, the remainder on the second.
#
#   bash scripts/sync_usb_split.sh <instrument> <run_id> <first_usb> <second_usb> [reserve_gb]
#   bash scripts/sync_usb_split.sh NovaSeqX xR136 /mnt/extusb3 /mnt/extusb4
#
# Lanes are taken in order (lane1, lane2, ...) and put on <first_usb> while they
# fit in its free space minus reserve_gb (default 200); from the first lane that
# does not fit, every later lane goes to <second_usb>, so each drive holds a
# contiguous lane range. The split is decided once and saved in
# .usb_split_plan in the run dir: a retry after a failed copy reuses it instead
# of re-planning against a drive that is already partly filled. Delete the file
# to re-plan. Each half is copied and verified by scripts/sync_usb.sh.
set -euo pipefail

usage="sync_usb_split.sh <instrument> <run_id> <first_usb> <second_usb> [reserve_gb]"
instrument="${1:?Usage: $usage}"
run_id="${2:?Usage: $usage}"
first="${3:?Usage: $usage}"
second="${4:?Usage: $usage}"
reserve_gb="${5:-200}"

here="$(dirname "$(realpath "$0")")"
run_dir="$(dirname "$here")"
plan="$run_dir/.usb_split_plan"

for m in "$first" "$second"; do
    mountpoint -q "$m" || { echo "ERROR: $m is not mounted" >&2; exit 1; }
done

if [[ ! -f "$plan" ]]; then
    [[ -d "$run_dir/output" ]] || { echo "ERROR: $run_dir has no output/" >&2; exit 1; }
    avail=$(( $(df --output=avail -B1 "$first" | tail -1) - reserve_gb * 1024 * 1024 * 1024 ))
    lanes_a=(); lanes_b=(); used=0
    for d in $(ls -d "$run_dir"/output/lane*/ | sort -V); do
        lane=$(basename "$d")
        size=$(du -sb --exclude 'Undetermined_S0_*.fastq.gz' "$d" | cut -f1)
        if (( ${#lanes_b[@]} == 0 && used + size <= avail )); then
            lanes_a+=("${lane#lane}"); used=$(( used + size ))
        else
            lanes_b+=("${lane#lane}")
        fi
        echo "[sync_usb_split] $lane $(( size / 1024**3 ))G"
    done
    a=$(IFS=,; echo "${lanes_a[*]}"); b=$(IFS=,; echo "${lanes_b[*]}")
    printf 'FIRST=%s\nFIRST_LANES=%s\nSECOND=%s\nSECOND_LANES=%s\n' "$first" "$a" "$second" "$b" > "$plan"
    echo "[sync_usb_split] planned: $first lanes [$a] ($(( used / 1024**3 ))G of $(( avail / 1024**3 ))G usable), $second lanes [$b]"
fi

# shellcheck disable=SC1090
source "$plan"
echo "[sync_usb_split] plan: $FIRST lanes [$FIRST_LANES], $SECOND lanes [$SECOND_LANES]"
rc=0
if [[ -n "$FIRST_LANES" ]]; then
    bash "$here/sync_usb.sh" "$instrument" "$run_id" "$FIRST" "$FIRST_LANES" || rc=1
fi
if [[ -n "$SECOND_LANES" ]]; then
    bash "$here/sync_usb.sh" "$instrument" "$run_id" "$SECOND" "$SECOND_LANES" || rc=1
fi
exit "$rc"
