"""No unconditional `du -sh` in the transfer and notification scripts.

The processed run dir lives on the NFS-mounted JBOD, where du costs one round trip
per file: on a finished run it took over 20 minutes just to print the size line at
the top of backup_processed_run.sh, before rsync even started. The log-only sizes are
now opt-in (SIZE_SCAN=1), the backups report rsync's own "Total file size" instead,
and the two emails that need a size go through a bounded, parallel dir_size().
"""
import os
import re
import subprocess

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = [
    "backup_processed_run.sh",
    "backup_raw_run.sh",
    "sync_run.sh",
    "publish_run.sh",
    "notify_staging_deletable.sh",
    "backup_from_mirror.sh",
]


def lines(name):
    with open(os.path.join(REPO, "scripts", name)) as fh:
        return fh.read().splitlines()


def test_every_du_is_opt_in_or_inside_dir_size():
    offenders = []
    for name in SCRIPTS:
        src = lines(name)
        for i, line in enumerate(src):
            if "du -sh" not in line or line.lstrip().startswith("#"):
                continue
            context = "\n".join(src[max(0, i - 6):i + 1])
            if "SIZE_SCAN" in context or "dir_size()" in context:
                continue
            offenders.append(f"{name}:{i + 1}: {line.strip()}")
    assert not offenders, "unguarded du -sh:\n" + "\n".join(offenders)


def test_backups_report_rsync_total_size():
    for name, tag in [("backup_processed_run.sh", "proc_backup"), ("backup_raw_run.sh", "raw_backup")]:
        text = "\n".join(lines(name))
        assert re.search(rf'\[{tag}\] size: .*Total file size.*stats_file', text), name


def _extract_dir_size(name):
    text = "\n".join(lines(name))
    m = re.search(r"^dir_size\(\) \{\n.*?^\}\n", text, re.S | re.M)
    assert m, f"dir_size() not found in {name}"
    return m.group(0)


def test_dir_size_reports_a_size_and_na_for_missing(tmp_path):
    tmp_path = str(tmp_path)  # run_tests.py passes a str, pytest a Path
    with open(os.path.join(tmp_path, "f"), "wb") as fh:
        fh.write(b"x" * 10000)
    for name in ("notify_staging_deletable.sh", "backup_from_mirror.sh"):
        fn = _extract_dir_size(name)
        out = subprocess.run(
            ["bash", "-c", fn + '\ndir_size "$1"; dir_size "$1/missing"', "_", tmp_path],
            capture_output=True, text=True, check=True,
        ).stdout.split("\n")
        assert out[0] and out[0] != "n/a", (name, out)
        assert out[1] == "n/a", (name, out)
