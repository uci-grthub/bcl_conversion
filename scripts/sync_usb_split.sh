#!/bin/bash
# sync_usb_split -- copy a run's output/ to one USB drive, overflowing to a
# second drive only if one is given and the first is too small.
#
#   bash scripts/sync_usb_split.sh <instrument> <run_id> <usb_base> [overflow_usb_base]
#   bash scripts/sync_usb_split.sh NovaSeqX xR136 /mnt/extusb4
#   bash scripts/sync_usb_split.sh NovaSeqX xR136 /mnt/extusb3 /mnt/extusb4
#
# Before copying, each lane under output/ is measured (Undetermined_S0_* left
# out, as sync_usb.sh leaves them out) and checked against <usb_base>'s free
# space minus USB_RESERVE_GB (env, default 200):
#   - everything fits: the whole run goes to <usb_base>, exactly as
#     `sync_usb.sh <instrument> <run_id> <usb_base>` would copy it; the overflow
#     drive, if given, is not used.
#   - it does not fit and an overflow drive is given: lanes go to <usb_base> in
#     order while they fit, and from the first lane that does not, every later
#     lane goes to the overflow drive, so each drive holds a contiguous range.
#   - it does not fit and no overflow drive is given: nothing is copied and the
#     script exits 1, so a drive is never filled halfway.
# The decision is saved in .usb_split_plan in the run dir; a retry after a
# failed copy reuses it instead of re-planning against a drive that is already
# partly filled. Delete the file to re-plan. Copies and checks go through
# scripts/sync_usb.sh.
set -euo pipefail

usage="sync_usb_split.sh <instrument> <run_id> <usb_base> [overflow_usb_base]"
instrument="${1:?Usage: $usage}"
run_id="${2:?Usage: $usage}"
first="${3:?Usage: $usage}"
second="${4:-}"
reserve_gb="${USB_RESERVE_GB:-200}"

here="$(dirname "$(realpath "$0")")"
run_dir="$(dirname "$here")"
plan="$run_dir/.usb_split_plan"
gb() { echo "$(( $1 / 1024**3 ))G"; }

if [[ ! -f "$plan" ]]; then
    mountpoint -q "$first" || { echo "ERROR: $first is not mounted" >&2; exit 1; }
    [[ -d "$run_dir/output" ]] || { echo "ERROR: $run_dir has no output/" >&2; exit 1; }
    avail=$(( $(df --output=avail -B1 "$first" | tail -1) - reserve_gb * 1024**3 ))
    lanes_a=(); lanes_b=(); used=0; total=0
    for d in $(ls -d "$run_dir"/output/lane*/ | sort -V); do
        lane=$(basename "$d")
        size=$(du -sb --exclude 'Undetermined_S0_*.fastq.gz' "$d" | cut -f1)
        total=$(( total + size ))
        if (( ${#lanes_b[@]} == 0 && used + size <= avail )); then
            lanes_a+=("${lane#lane}"); used=$(( used + size ))
        else
            lanes_b+=("${lane#lane}")
        fi
        echo "[sync_usb_split] $lane $(gb "$size")"
    done
    if (( ${#lanes_b[@]} == 0 )); then
        echo "[sync_usb_split] all lanes ($(gb "$total")) fit on $first ($(gb "$avail") usable)"
        printf 'FIRST=%s\nFIRST_LANES=\nSECOND=\nSECOND_LANES=\n' "$first" > "$plan"
    elif [[ -z "$second" ]]; then
        echo "ERROR: run needs $(gb "$total") but $first has $(gb "$avail") usable" \
             "(free minus ${reserve_gb}G reserve); nothing copied." \
             "Give an overflow drive as the 4th argument." >&2
        exit 1
    else
        mountpoint -q "$second" || { echo "ERROR: $second is not mounted" >&2; exit 1; }
        a=$(IFS=,; echo "${lanes_a[*]}"); b=$(IFS=,; echo "${lanes_b[*]}")
        printf 'FIRST=%s\nFIRST_LANES=%s\nSECOND=%s\nSECOND_LANES=%s\n' "$first" "$a" "$second" "$b" > "$plan"
        echo "[sync_usb_split] planned: $first lanes [$a] ($(gb "$used") of $(gb "$avail") usable), overflow $second lanes [$b]"
    fi
fi

# shellcheck disable=SC1090
source "$plan"
if [[ -z "$SECOND_LANES" ]]; then
    echo "[sync_usb_split] plan: whole run to $FIRST"
    exec bash "$here/sync_usb.sh" "$instrument" "$run_id" "$FIRST"
fi
echo "[sync_usb_split] plan: $FIRST lanes [$FIRST_LANES], overflow $SECOND lanes [$SECOND_LANES]"
rc=0
if [[ -n "$FIRST_LANES" ]]; then
    bash "$here/sync_usb.sh" "$instrument" "$run_id" "$FIRST" "$FIRST_LANES" || rc=1
fi
bash "$here/sync_usb.sh" "$instrument" "$run_id" "$SECOND" "$SECOND_LANES" || rc=1
exit "$rc"
