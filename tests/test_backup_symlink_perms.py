"""The processed-backup verify must not fail on symlink permission bits.

Linux cannot set a symlink's mode, so a dry-run rsync against the HPC3 share
lists every symlink as `.L...p.....` on every pass. The fqtk demux leaves such
links under output/<lane>/fqtk/, and xR134's backup failed verification forever
because of them. The filter drops exactly that line shape and nothing else.
"""
import os
import subprocess

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO, "scripts", "backup_processed_run.sh")


def real_diffs(text):
    out = subprocess.run(
        ["bash", "-c", f'set -euo pipefail; source "{SCRIPT}"; _proc_backup_real_diffs'],
        input=text, capture_output=True, text=True, check=True,
    )
    return out.stdout.splitlines()


def test_symlink_perm_only_lines_are_dropped():
    lines = (
        ".L...p..... xR134/output/lane2/fqtk/B3.R1.fq.gz -> /staging/x/R1.fastq.gz\n"
        ".L...p..... xR134/output/lane2/fqtk/B3.R2.fq.gz -> /staging/x/R2.fastq.gz\n"
    )
    assert real_diffs(lines) == []


def test_empty_input_is_clean_and_exits_zero():
    assert real_diffs("") == []


def test_real_differences_are_kept():
    keep = [
        "cL+++++++++ xR134/output/lane2/fqtk/new.fq.gz -> /staging/x/new.fastq.gz",
        ".L.c....... xR134/output/lane2/fqtk/moved.fq.gz -> /staging/x/other.fastq.gz",
        ".L...p.o... xR134/output/lane2/fqtk/owner.fq.gz -> /staging/x/o.fastq.gz",
        "<f.st...... xR134/output/lane2/S1_R1.fastq.gz",
        ".f...p..... xR134/output/lane2/S1_R2.fastq.gz",
        ">f+++++++++ xR134/reports/summary.html",
        "cd+++++++++ xR134/output/lane9/",
    ]
    text = "\n".join(keep + [".L...p..... xR134/output/lane2/fqtk/x -> /y"]) + "\n"
    assert real_diffs(text) == keep
