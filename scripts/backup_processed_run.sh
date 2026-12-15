#!/bin/bash
# processed_novaseqx_backup -- copy a PROCESSED run directory (FASTQs, reports,
# metadata, masking sweeps) from staging to HPC3.
#
#   processed_novaseqx_backup <run> [dest_base] [host]
#
#   <run>       run dir name under /staging/nextcloud/testing_illumina/<instrument>
#               (resolved case-insensitively across instruments), or an absolute
#               path to the run dir itself
#   dest_base   remote parent dir (default /dfs3b/ucightf_lab/NSProcessed); the
#               run dir is created as a NEW subdirectory inside it
#   host        ssh target (default hpc3 -- see ~/.ssh/config ControlMaster)
#
#   DRY_RUN=1      show what would transfer, move nothing
#   SKIP_SWEEPS=1  omit sweeps/ (masking-sweep variants)
#   KEEP_PIXI=1    include .pixi/ (~1.2 G of rebuildable environment)
#   BWLIMIT=50M    pass --bwlimit to rsync (shared uplink courtesy)
#   BACKUP_GROUP=<grp>     group to own the copy on the share, default ucightf_lab_share
#                          (empty to disable). NOT "ucightf": that resolves on HPC3
#                          to a different group with no dfs3b allocation, so every
#                          write fails with "Disk quota exceeded (122)".
#
# example:
#   (no login step needed: the script opens its own hpc3 connection by key
#   auth. Only if the key is rejected does it ask for `ssh -fN hpc3` + DUO.)
#   processed_novaseqx_backup xR112
#
# This is the processed-data counterpart to raw_novaseqx_backup (raw BCLs ->
# NSRaw) in ~/.bash_functions, and shares its SSH/sftp conventions: no -W, so an
# interrupted multi-terabyte copy resumes by delta rather than restarting every
# file; --partial --append-verify to keep the partial pieces; no -z because
# .fastq.gz/.cbcl are already compressed; remote checks via sftp because
# access-hpc3 permits no arbitrary remote commands.
#
# Unlike sync_run (local NFS) this does NOT fan output/ out across parallel
# rsyncs. rsync only preserves hardlinks among files it sees in ONE invocation,
# and a masking sweep hardlinks R1/I1/I2 from the run's own output/ into each
# variant under sweeps/ -- splitting the transfer would re-send each of those as
# a full copy. One pass with -H keeps them shared on the remote too. The single
# stream is also the right shape for SSH, where the bottleneck is the link and
# the cipher, not NFS round-trip latency.
# ---------------------------------------------------------------------------

# Report the group the copy actually landed in. sftp because access-hpc3 refuses
# arbitrary remote commands; `ls -l` on the PARENT, because sftp's ls on a
# directory lists its contents rather than the directory itself.
#
# A warning, never a failure: the data is transferred and verified by the time
# this runs, and a wrong group is a permissions problem to fix, not a reason to
# report a completed multi-terabyte backup as failed.
_backup_report_group() {
    local host="$1" dest_base="$2" name="$3" want="$4" tag="$5"
    [[ -n "$want" ]] || return 0

    local listing got
    if ! listing=$(printf 'ls -l "%s"\n' "$dest_base" | sftp -b - "$host" 2>&1); then
        echo "[$tag] WARNING: could not list ${host}:${dest_base} to confirm the group" >&2
        return 0
    fi
    # drwxrws--- 5 user group ... name
    got=$(echo "$listing" | awk -v n="$name" '$NF == n {print $4; exit}')
    if [[ -z "$got" ]]; then
        echo "[$tag] WARNING: $name not found in the listing of $dest_base" >&2
    elif [[ "$got" != "$want" ]]; then
        echo "[$tag] WARNING: ${name} is group '${got}', expected '${want}'" >&2
        echo "[$tag]          the transferring account may not be a member of ${want}" >&2
    else
        echo "[$tag] group:    $name is group '$got' on the share"
    fi
}

# Log the transfer's wall time and byte counts to the shared transfer-times
# database (scripts/transfer_db.py; TRANSFER_DB overrides its location). A
# warning, never a failure, for the same reason as the group check: bookkeeping
# must not fail a backup, nor mask how the backup itself turned out.
_backup_record_transfer() {
    local tag="$1"
    shift
    local out
    if out=$(python3 "$(dirname "${BASH_SOURCE[0]}")/transfer_db.py" record "$@" 2>&1); then
        echo "[$tag] $out"
    else
        echo "[$tag] WARNING: transfer time not recorded: ${out##*$'\n'}" >&2
    fi
}

processed_novaseqx_backup() {
    local run="${1:?Usage: processed_novaseqx_backup <run> [dest_base] [host]}"
    local dest_base="${2:-/dfs3b/ucightf_lab/NSProcessed}"
    local host="${3:-hpc3}"
    local src_base="/staging/nextcloud/testing_illumina"
    local backup_group="${BACKUP_GROUP-ucightf_lab_share}"

    # Accept either a bare run dir name or an absolute path; strip any trailing
    # slash, since the nesting behaviour below depends on its absence.
    local src=""
    if [[ "$run" == /* ]]; then
        src="${run%/}"
    else
        # The instrument dir is not given (processed runs live under
        # <instrument>/<run_id>) and its casing on disk varies (NovaSeqX vs
        # NovaSeqx), so match case-insensitively the way sync_run does.
        src=$(find "$src_base" -maxdepth 2 -mindepth 2 -type d \
              -ipath "$src_base/*/${run%/}" -print -quit 2>/dev/null)
    fi

    if [[ -z "$src" || ! -d "$src" ]]; then
        echo "ERROR: run dir not found: ${run} (searched $src_base/*/)" >&2
        return 1
    fi

    # Refuse a run whose conversion has not delivered. Backing up mid-pipeline
    # produces a copy that looks complete and silently isn't -- the same failure
    # raw_novaseqx_backup guards with RTAComplete.txt. The processed equivalent is
    # the per-project md5sums.txt each delivered project gets at the end of
    # conversion; if none exists, nothing has been delivered yet.
    if ! compgen -G "$src/output/*/*/md5sums.txt" >/dev/null; then
        echo "ERROR: no output/*/*/md5sums.txt in $src -- run has not finished delivering" >&2
        return 1
    fi

    # A held snakemake lock means a run is in flight right now and outputs are
    # still being written; copying under it captures half-written FASTQs.
    if compgen -G "$src/.snakemake/locks/*" >/dev/null; then
        echo "ERROR: $src/.snakemake/locks is not empty -- a snakemake run is active" >&2
        echo "       wait for it to finish (or clear a stale lock) before backing up" >&2
        return 1
    fi

    # One multiplexed SSH connection carries every command below. With no master
    # open, start one by key auth (the normal path, cron included). BatchMode never
    # prompts, so if the key is rejected this fails fast instead of hanging on DUO,
    # and the operator opens the master by hand with `ssh -fN hpc3`.
    if ! ssh -O check "$host" >/dev/null 2>&1 \
       && ! ssh -fN -o BatchMode=yes "$host" 2>/dev/null; then
        echo "ERROR: no SSH master connection to '$host' and key auth failed." >&2
        echo "       Run 'ssh -fN $host' first and answer the DUO prompt." >&2
        return 1
    fi

    # access-hpc3 is a restricted transfer node: it serves rsync/scp/sftp but
    # rejects arbitrary remote commands ("Command '[' not allowed"), so the dest
    # check and free-space report both go through sftp rather than ssh. The lab
    # share is shared, so require the parent to exist rather than mkdir -p it --
    # a typo'd dest_base must fail, not litter a new directory.
    local remote_df
    if ! remote_df=$(printf 'cd "%s"\ndf -h .\n' "$dest_base" \
                     | sftp -b - "$host" 2>&1); then
        echo "ERROR: remote dest not reachable: ${host}:${dest_base}" >&2
        echo "$remote_df" | sed 's/^/[proc_backup]   /' >&2
        return 1
    fi

    local name dest
    name=$(basename "$src")
    dest="${dest_base}/${name}"

    # .pixi is a per-platform environment rebuilt from pixi.lock, which travels
    # with the run dir -- 1.2 G of binaries that are the one thing here nobody
    # needs a copy of. Everything else (metadata, logs, benchmarks, .snakemake
    # provenance, Reports) is small and is kept.
    #
    # Anchored patterns name the run dir: $src goes over without a trailing slash,
    # so the transfer root is its parent and '/.pixi' alone would never match.
    #
    # The .post_*/.auto_launch lock files are cron bookkeeping whose mtime every
    # tick bumps (`exec N>lock`), so the verify pass would always see them differ.
    local -a excludes=(--exclude '.DS_Store'
                       --exclude "/${name}/.post_*.lock"
                       --exclude "/${name}/.auto_launch.lock"
                       --exclude 'Undetermined_S0_*.fastq.gz')
    [[ -z "${KEEP_PIXI:-}" ]] && excludes+=(--exclude "/${name}/.pixi")
    [[ -n "${SKIP_SWEEPS:-}" ]] && excludes+=(--exclude "/${name}/sweeps")

    # The copy has to land in the lab group so anyone in the lab can read it.
    # -a preserves the source group, and 'grthcloud' means nothing on HPC3, so
    # without this every file arrives owned by the transferring user's default
    # group and the share is a backup only that one person can use.
    #
    # The group is 'ucightf_lab_share', NOT the local 'ucightf'. Both names
    # resolve on HPC3, but only ucightf_lab_share owns the share's dfs3b quota;
    # mapping to ucightf charges a group with no allocation, and every write
    # dies with "Disk quota exceeded (122)" a couple of gigabytes in.
    #
    # This has to be an rsync option rather than a chgrp afterwards: access-hpc3
    # is a restricted transfer node and refuses arbitrary remote commands, which
    # is the same reason the checks above go through sftp.
    #
    # It goes on EVERY rsync here, including the verification pass. That pass
    # re-runs the transfer as a dry run and treats any remaining output as
    # missing data -- so if it did not also map the group, it would see a group
    # it wants to change on every file and report a complete backup as broken.
    local -a group_opts=()
    if [[ -n "$backup_group" ]]; then
        if ! rsync --help 2>&1 | grep -q -- '--chown'; then
            echo "ERROR: rsync $(rsync --version | head -1 | awk '{print $3}') has no --chown (needs 3.1.0+)" >&2
            echo "       set BACKUP_GROUP= to transfer without setting the group" >&2
            return 1
        fi
        group_opts=(--chown=":$backup_group")
    fi

    local -a rsync_opts=(-a -H --partial --append-verify)
    [[ -n "${BWLIMIT:-}" ]] && rsync_opts+=(--bwlimit="$BWLIMIT")

    # No du here by default: on the NFS-mounted JBOD it costs one round trip per
    # file (20+ minutes on a processed run) just to print a number. The size is
    # reported from rsync's own --stats after the transfer. SIZE_SCAN=1 restores it.
    if [[ "${SIZE_SCAN:-0}" == "1" ]]; then
        echo "[proc_backup] src:  $src ($(du -sh "$src" 2>/dev/null | cut -f1))"
    else
        echo "[proc_backup] src:  $src"
    fi
    echo "[proc_backup] dest: ${host}:${dest}"
    echo "[proc_backup] excluded: ${excludes[*]}"
    echo "[proc_backup] group:    ${backup_group:-<source group, unmapped>}"
    echo "[proc_backup] hardlinks preserved (-H) across output/ and sweeps/ in one pass"
    echo "$remote_df" | grep -vE '^sftp>' | sed 's/^/[proc_backup] df: /'

    if [[ -n "${DRY_RUN:-}" ]]; then
        echo "[proc_backup] DRY_RUN -- no data will be transferred"
        rsync -anH --itemize-changes "${group_opts[@]}" "${excludes[@]}" \
            "$src" "${host}:${dest_base}/"
        return $?
    fi

    # The output is teed to a temp file so the --stats byte counts can go to the
    # transfer-times database. The brace group keeps rsync's own exit status
    # (not tee's) and stops set -e aborting before the failure is recorded.
    local stats_file started finished rsync_status=0
    stats_file=$(mktemp "${TMPDIR:-/tmp}/proc_backup_stats.XXXXXX")
    started=$(date +%s)
    {
        rsync "${rsync_opts[@]}" --info=progress2 --stats -h \
            "${group_opts[@]}" "${excludes[@]}" "$src" "${host}:${dest_base}/" \
            | tee "$stats_file"
        rsync_status=${PIPESTATUS[0]}
    } || true
    finished=$(date +%s)
    local -a record=(--kind processed --name "$name" --run-id "$name"
                     --src "$src" --dest "${host}:${dest}"
                     --started "$started" --finished "$finished"
                     --rsync-exit "$rsync_status" --stats-file "$stats_file"
                     --bwlimit "${BWLIMIT:-}")

    if [[ "$rsync_status" -ne 0 ]]; then
        _backup_record_transfer proc_backup "${record[@]}" --status failed
        rm -f "$stats_file"
        echo "[proc_backup] ERROR: transfer failed -- rerun to resume" >&2
        return 1
    fi
    echo "[proc_backup] size: $(grep -m1 '^Total file size' "$stats_file" | sed 's/^Total file size: *//')"

    # --append-verify skips any file already the same size on the remote, so a
    # same-size file that changed (a git ref, a rewritten pack, an edited script)
    # is never updated and the verify below flags it on every run. One ordinary
    # pass fixes those by delta; it only touches files whose size/mtime still
    # differ, so after a full transfer it is a quick file-list walk.
    local -a update_opts=(-a -H)
    [[ -n "${BWLIMIT:-}" ]] && update_opts+=(--bwlimit="$BWLIMIT")
    if ! rsync "${update_opts[@]}" "${group_opts[@]}" "${excludes[@]}" "$src" "${host}:${dest_base}/"; then
        _backup_record_transfer proc_backup "${record[@]}" --status failed
        rm -f "$stats_file"
        echo "[proc_backup] ERROR: same-size update pass failed -- rerun to resume" >&2
        return 1
    fi

    # Verify by re-running as a dry run: anything still listed did not land.
    # No --delete here; this must never be able to remove anything on the share.
    echo "[proc_backup] verifying..."
    local diff
    # logs/cron_run.log is copied but not verified: the cron wrapper appends this
    # very backup's output to it, so it always differs by the time we check.
    diff=$(rsync -anH --itemize-changes "${group_opts[@]}" "${excludes[@]}" \
           --exclude "/${name}/logs/cron_run.log" \
           "$src" "${host}:${dest_base}/" | _proc_backup_real_diffs)
    if [[ -n "$diff" ]]; then
        _backup_record_transfer proc_backup "${record[@]}" --status incomplete
        rm -f "$stats_file"
        echo "[proc_backup] ERROR: mirror incomplete, still differing:" >&2
        echo "$diff" | head -20 >&2
        return 1
    fi

    _backup_record_transfer proc_backup "${record[@]}" --status ok
    rm -f "$stats_file"

    _backup_report_group "$host" "$dest_base" "$name" "$backup_group" proc_backup

    echo "[proc_backup] complete and verified: ${host}:${dest}"
}

# Filter verify-pass itemize output down to differences that mean missing data.
# Drops symlinks whose only difference is the permission bits (`.L...p.....`):
# Linux cannot set a symlink's mode, so rsync re-reports these on every pass
# against the HPC3 share and the verify could never come back clean (seen with
# the output/<lane>/fqtk/ links fqtk demux creates). Anything else -- a missing
# or retargeted link (cL+++++++ / .L.c...), or any regular file -- is kept.
# Always exits 0 so `set -o pipefail` does not trip when nothing is left.
_proc_backup_real_diffs() {
    grep -vE '^\.L\.\.\.p\.\.\.\.\.[[:space:]]' || true
}

# Allow direct execution: `bash scripts/backup_processed_run.sh <run> ...`
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    set -euo pipefail
    processed_novaseqx_backup "$@"
fi
