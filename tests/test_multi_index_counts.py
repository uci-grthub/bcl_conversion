"""Read counts for samples demultiplexed on several index pairs.

A ScaleBio sample (and any other multi-index sample) is one Sample_ID on several
sample-sheet rows, one per i7. BCL Convert merges those rows into one FASTQ set,
but Demultiplex_Stats.csv still holds one row per index pair. The sample's read
count is the sum of those rows, not whichever row happens to come first.
"""
import csv
import os
import sys

import pandas as pd

from _helpers import Stub, load_rule_body, load_workflow_defs_helpers

_helpers = load_workflow_defs_helpers()

COMPILE_BODY = load_rule_body("compile_read_counts",
                              end_marker="rule send_read_counts_email:")

LIBRARY = "xR901"
CONFIG_ID = "lane8"
PROJECT = "ScaleS_RNA"
I7S = ["ATCTGCAGTC", "CAGAAGCTAG", "GCTCTCGCCT", "TGAGCATAGA"]
SAMPLES = {
    # Sample_ID: (i5, reads per i7 row)
    "ScaleRNA-AP1_1A": ("TCGGATTCGG", [844478, 694483, 774483, 724841]),
    "ScaleRNA-AP1_1B": ("TCCGGCTTAT", [3263376, 2594807, 2957108, 2696895]),
}


def build_run(root, stats_project=PROJECT):
    map_dir = os.path.join(root, "results", CONFIG_ID)
    reports_dir = os.path.join(root, "output", CONFIG_ID, "Reports")
    os.makedirs(map_dir, exist_ok=True)
    os.makedirs(reports_dir, exist_ok=True)

    # The renaming map carries one row per sample (the first i7), as
    # generate_samplesheet writes it for ScaleBio.
    pd.DataFrame([
        {"Sample_ID": sid, "Sample_Name": sid, "Sample_Project": PROJECT,
         "Lane": 8, "index": I7S[0], "index2": i5, "Run": LIBRARY,
         "Group": 1, "Position": f"P{n:03d}", "orientation": "original"}
        for n, (sid, (i5, _)) in enumerate(SAMPLES.items(), start=1)
    ]).to_csv(os.path.join(map_dir, f"renaming_map_{CONFIG_ID}_effective.csv"),
              index=False)

    rows = []
    for sid, (i5, reads) in SAMPLES.items():
        for i7, n in zip(I7S, reads):
            rows.append({"Lane": 8, "SampleID": sid, "Sample_Project": stats_project,
                         "Index": f"{i7}-{i5}", "# Reads": n})
    rows.append({"Lane": 8, "SampleID": "Undetermined",
                 "Sample_Project": "Undetermined", "Index": "", "# Reads": 5})
    stats = os.path.join(reports_dir, "Demultiplex_Stats.csv")
    pd.DataFrame(rows).to_csv(stats, index=False)
    return stats


def compile_counts(root, stats_project=PROJECT):
    build_run(root, stats_project)
    out_csv = os.path.join("results", f"{LIBRARY}-count.csv")
    os.makedirs(os.path.join(root, "logs"), exist_ok=True)
    map_path = os.path.join("results", CONFIG_ID,
                            f"renaming_map_{CONFIG_ID}_effective.csv")
    namespace = {
        "input": Stub(maps=[map_path]),
        "output": Stub(csv=out_csv),
        "log": [os.path.join("logs", "compile_read_counts.log")],
        "LIBRARY": LIBRARY,
        "FLEXBAR_CONFIGS": [],
        "FQTK_CONFIGS": [],
        "FQTK_CONFIG_RENAMING_MAP": {},
        "is_parse_or_10x": lambda project, lane=None, group=None: True,
        "rc_index_label": _helpers["rc_index_label"],
        "rc_tags_label": _helpers["rc_tags_label"],
    }
    previous_cwd = os.getcwd()
    saved_stdout, saved_stderr = sys.stdout, sys.stderr
    os.chdir(root)
    try:
        exec(compile(COMPILE_BODY, "<compile_read_counts>", "exec"), namespace)
    finally:
        if sys.stdout is not saved_stdout:
            sys.stdout.close()
        sys.stdout, sys.stderr = saved_stdout, saved_stderr
        os.chdir(previous_cwd)

    with open(os.path.join(root, out_csv)) as handle:
        rows = list(csv.reader(handle))
    header = rows[0]
    sample_at = header.index("sample")
    counts_at = header.index("counts")
    return {row[sample_at]: int(row[counts_at].replace(",", ""))
            for row in rows[1:] if row[sample_at].strip()}


def test_compiled_count_sums_every_index_pair(tmp_path):
    counts = compile_counts(str(tmp_path))
    assert counts == {sid: sum(reads) for sid, (_, reads) in SAMPLES.items()}


def test_compiled_count_sums_when_the_project_drifted(tmp_path):
    # Stats recorded under an older project name: the (Lane, SampleID) fallback
    # finds four rows for one sample, all under one project, and must sum them.
    counts = compile_counts(str(tmp_path), stats_project="ScaleS_RNA_old")
    assert counts == {sid: sum(reads) for sid, (_, reads) in SAMPLES.items()}


def test_report_counts_sum_every_index_pair(tmp_path):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
    from generate_report import load_demux_counts

    stats = build_run(str(tmp_path))
    by_index, by_sample, pairs, undetermined = load_demux_counts(stats)
    for sid, (i5, reads) in SAMPLES.items():
        assert by_sample[(PROJECT, sid)] == sum(reads)
        assert by_index[(PROJECT, f"{I7S[0]}-{i5}")] == reads[0]
        assert pairs[(PROJECT, sid)] == [
            (f"{i7}-{i5}", n) for i7, n in zip(I7S, reads)]
    assert undetermined == 5


def _report_module():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
    import generate_report
    return generate_report


def test_barcode_cell_lists_every_index_pair_with_its_reads():
    cell = _report_module().barcode_cell_html(
        "ATCTGCAGTC-TCGGATTCGG",
        [("ATCTGCAGTC-TCGGATTCGG", 844478), ("CAGAAGCTAG-TCGGATTCGG", 694483),
         ("GCTCTCGCCT-TCGGATTCGG", 774483), ("TGAGCATAGA-TCGGATTCGG", 724841)])
    import re
    # A table of its own: one row per pair, index and reads in separate cells.
    assert "<table" in cell and "<br>" not in cell
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", cell, re.S)
    cells = [re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.S) for r in rows]
    assert cells[0] == ["Index pair", "Reads"]
    assert cells[1:] == [["ATCTGCAGTC-TCGGATTCGG", "844,478"],
                         ["CAGAAGCTAG-TCGGATTCGG", "694,483"],
                         ["GCTCTCGCCT-TCGGATTCGG", "774,483"],
                         ["TGAGCATAGA-TCGGATTCGG", "724,841"]]
    assert "4 index pairs" in cell


def test_barcode_cell_is_the_plain_barcode_for_one_pair():
    report = _report_module()
    assert report.barcode_cell_html("ACGT-TTGG", None) == "ACGT-TTGG"
    assert report.barcode_cell_html("ACGT-TTGG", [("ACGT-TTGG", 10)]) == "ACGT-TTGG"
