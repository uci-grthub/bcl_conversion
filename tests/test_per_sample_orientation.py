"""pick_orientation decides per sample, not per project.

The RC pass flips every sample of a suspect project. In a combinatorial-index
project where one sample was submitted reversed, that pass recovers the one
sample and loses all the others, so a per-project total kept 'original' and
delivered the reversed sample empty. Reported case: xR131 L4 G2 LeeG, sample
A7 submitted with i7 GTATCTC, present as GAGATAC: 0 reads forward, 45.7M RC.
"""
import csv
import json
import os

import pandas as pd

from _helpers import Stub, load_rule_body, load_workflow_defs_helpers, revcomp

_helpers = load_workflow_defs_helpers()
decide_sample_orientations = _helpers["decide_sample_orientations"]
rc_pass_fix_types = _helpers["rc_pass_fix_types"]
merge_demux_stats_rows = _helpers["merge_demux_stats_rows"]
apply_orientation_to_map = _helpers["apply_orientation_to_map"]

PROJECT = "LeeG_DNAseq_D_algonquin"
OTHER = "KvonE_EKSE_2plex"
SAMPLES = {PROJECT: ["F8", "F10", "A7"], OTHER: ["K1"]}
SUSPECTS = [{"project": PROJECT, "expected_pair": "GTATCTC+TCTACTCT",
             "fix_type": "i7_rc", "rc_hits": 45_000_000}]

MAP_ROWS = [
    # Sample_ID, Project, index, index2, Position
    ("F8", PROJECT, "TCAAGTG", "GCGATCTA", "P003"),
    ("F10", PROJECT, "TCAAGTG", "ATAGAGAG", "P004"),
    ("A7", PROJECT, "GTATCTC", "TCTACTCT", "P011"),
    ("K1", OTHER, "GGCTAC", "", "P001"),
]
STATS_FIELDS = ["Lane", "SampleID", "Sample_Project", "Index", "# Reads"]


def map_df():
    return pd.DataFrame(
        [{"Sample_ID": s, "Sample_Name": s, "Sample_Project": p, "Lane": "4",
          "index": i7, "index2": i5, "Run": "xR131", "Group": "2", "Position": pos}
         for s, p, i7, i5, pos in MAP_ROWS])


def counts(**reads):
    return {(OTHER if s == "K1" else PROJECT, s): n for s, n in reads.items()}


ORIG = counts(F8=300_000_000, F10=380_000_000, A7=0, K1=1_100_000_000)
# The RC pass flipped TCAAGTG for F8/F10 too, so they come out (near) empty.
RC = counts(F8=12, F10=0, A7=45_695_479, K1=1_100_000_000)


def test_reported_case_keeps_both_orientations():
    project, samples = decide_sample_orientations(SUSPECTS, SAMPLES, ORIG, RC)

    assert project == {PROJECT: "rc_i7"}
    assert samples == {PROJECT: {"F8": "original", "F10": "original", "A7": "rc_i7"}}


def test_project_totals_alone_would_have_dropped_a7():
    """The old rule: original total 680M > RC total 46M, so A7 lost its reads."""
    orig_total = sum(v for (p, _), v in ORIG.items() if p == PROJECT)
    rc_total = sum(v for (p, _), v in RC.items() if p == PROJECT)
    assert orig_total > rc_total
    _, samples = decide_sample_orientations(SUSPECTS, SAMPLES, ORIG, RC)
    assert samples[PROJECT]["A7"] != "original"


def test_all_forward_project_stays_original():
    rc = counts(F8=0, F10=0, A7=0)
    project, samples = decide_sample_orientations(SUSPECTS, SAMPLES, ORIG, rc)
    assert project == {PROJECT: "original"}
    assert samples == {}


def test_fully_reversed_project_goes_rc_for_every_sample():
    orig = counts(F8=10, F10=0, A7=3)
    rc = counts(F8=300, F10=400, A7=45)
    project, samples = decide_sample_orientations(SUSPECTS, SAMPLES, orig, rc)
    assert project == {PROJECT: "rc_i7"}
    assert set(samples[PROJECT].values()) == {"rc_i7"}


def test_tie_and_missing_samples_stay_original():
    project, samples = decide_sample_orientations(
        SUSPECTS, SAMPLES, counts(A7=0), counts(A7=5))
    assert samples[PROJECT] == {"F8": "original", "F10": "original", "A7": "rc_i7"}


def test_label_is_the_flip_the_rc_pass_applied():
    """apply_rc_to_samplesheet flips a whole project by the fix type with most rc_hits."""
    suspects = [
        {"project": PROJECT, "fix_type": "i5_rc", "rc_hits": 10},
        {"project": PROJECT, "fix_type": "i7_rc", "rc_hits": 500},
        {"project": PROJECT, "fix_type": "i5_rc", "rc_hits": 20},
    ]
    assert rc_pass_fix_types(suspects) == {PROJECT: "rc_i7"}


def test_effective_map_flips_only_the_rc_sample():
    project, samples = decide_sample_orientations(SUSPECTS, SAMPLES, ORIG, RC)
    effective = apply_orientation_to_map(map_df(), project, samples).set_index("Sample_ID")

    assert effective.loc["A7", "index"] == "GAGATAC" == revcomp("GTATCTC")
    assert effective.loc["A7", "index2"] == "TCTACTCT"
    for sid in ("F8", "F10"):
        assert effective.loc[sid, "orientation"] == "original"
        assert effective.loc[sid, "index"] == "TCAAGTG"
    assert effective.loc["K1", "orientation"] == "original"


def test_effective_map_without_sample_file_keeps_project_behaviour():
    """Runs decided before the per-sample file existed name every sample alike."""
    effective = apply_orientation_to_map(map_df(), {PROJECT: "rc_i7"})
    rows = effective[effective["Sample_Project"] == PROJECT]
    assert (rows["orientation"] == "rc_i7").all()


def test_merge_demux_stats_takes_forward_rows_from_original_pass():
    orig = [{"SampleID": s, "Sample_Project": p, "# Reads": str(n)} for (p, s), n in ORIG.items()]
    rc = [{"SampleID": s, "Sample_Project": p, "# Reads": str(n)} for (p, s), n in RC.items()]
    rc.append({"SampleID": "Undetermined", "Sample_Project": "", "# Reads": "9"})

    merged = merge_demux_stats_rows(orig, rc, {(PROJECT, "F8"), (PROJECT, "F10")})
    by_sample = {r["SampleID"]: r["# Reads"] for r in merged}

    assert by_sample == {"F8": "300000000", "F10": "380000000", "A7": "45695479",
                         "K1": "1100000000", "Undetermined": "9"}
    assert [r["SampleID"] for r in merged] == [r["SampleID"] for r in rc]


# --- the shipped rule body, end to end on a staged lane -------------------------

def _stage(base, counts_by_sample, content_tag):
    lane = os.path.join(base, "lane4")
    os.makedirs(os.path.join(lane, "Reports"))
    with open(os.path.join(lane, "Reports", "Demultiplex_Stats.csv"), "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=STATS_FIELDS, lineterminator="\n")
        writer.writeheader()
        for s, p, i7, i5, pos in MAP_ROWS:
            writer.writerow({"Lane": "4", "SampleID": s, "Sample_Project": p,
                             "Index": f"{i7}-{i5}", "# Reads": counts_by_sample[(p, s)]})
    for s, p, i7, i5, pos in MAP_ROWS:
        proj = os.path.join(lane, p)
        os.makedirs(proj, exist_ok=True)
        for read in ("R1", "R2"):
            name = f"xR131-L4-G2-{pos}-{i7}-{i5}-{read}.fastq.gz" if i5 else f"xR131-L4-G2-{pos}-{i7}-{read}.fastq.gz"
            with open(os.path.join(proj, name), "w") as fh:
                fh.write(f"{content_tag}:{s}")
    open(os.path.join(lane, ".done"), "w").close()


def _run_pick_orientation(tmp_path, suspects):
    os.chdir(tmp_path)
    _stage(".output", ORIG, "orig")
    _stage(".output_rc", RC, "rc")
    os.makedirs("logs/lane4")
    os.makedirs("results/lane4")
    with open("logs/lane4/rc_candidates_lane4.json", "w") as fh:
        json.dump(suspects, fh)
    map_df().to_csv("results/lane4/renaming_map_lane4.csv", index=False)

    body = load_rule_body("pick_orientation", "checkpoint generate_effective_renaming_map",
                          kind="checkpoint")
    namespace = dict(_helpers)
    namespace.update({
        "pd": pd,
        "_effective_keep": set(),
        "input": Stub(candidates="logs/lane4/rc_candidates_lane4.json",
                      renaming_map="results/lane4/renaming_map_lane4.csv"),
        "output": Stub(decision="logs/lane4/orientation_decision_lane4.json"),
        "log": ["logs/lane4/pick_orientation_lane4.log"],
        "wildcards": Stub(config_id="lane4"),
    })
    exec(compile(body, "<pick_orientation>", "exec"), namespace)


def _read(path):
    with open(path) as fh:
        return fh.read()


def test_rule_assembles_mixed_project_from_both_passes(tmp_path):
    cwd = os.getcwd()
    try:
        _run_pick_orientation(tmp_path, SUSPECTS)

        assert json.load(open("logs/lane4/orientation_decision_lane4.json")) == {PROJECT: "rc_i7"}
        assert json.load(open("logs/lane4/orientation_samples_lane4.json")) == {
            PROJECT: {"F8": "original", "F10": "original", "A7": "rc_i7"}}

        proj = os.path.join(".output_rc/lane4", PROJECT)
        files = sorted(os.listdir(proj))
        assert len(files) == 6, files
        for f in files:
            sample = "A7" if "-P011-" in f else ("F8" if "-P003-" in f else "F10")
            want = "rc" if sample == "A7" else "orig"
            assert _read(os.path.join(proj, f)) == f"{want}:{sample}", f

        # Original copy of the project is gone; the other project is untouched there.
        assert not os.path.exists(os.path.join(".output/lane4", PROJECT))
        assert os.path.isdir(os.path.join(".output/lane4", OTHER))
        assert not os.path.exists(os.path.join(".output_rc/lane4", OTHER))

        stats = {r["SampleID"]: int(r["# Reads"]) for r in
                 csv.DictReader(open(".output_rc/lane4/Reports/Demultiplex_Stats.csv"))}
        assert stats == {"F8": 300_000_000, "F10": 380_000_000, "A7": 45_695_479, "K1": 1_100_000_000}
        assert os.path.exists("logs/lane4/Demultiplex_Stats_rc_pass_lane4.csv")
    finally:
        os.chdir(cwd)


def test_rule_with_no_suspects_writes_empty_decisions(tmp_path):
    cwd = os.getcwd()
    try:
        _run_pick_orientation(tmp_path, [])
        assert json.load(open("logs/lane4/orientation_decision_lane4.json")) == {}
        assert json.load(open("logs/lane4/orientation_samples_lane4.json")) == {}
        assert os.path.isdir(os.path.join(".output/lane4", PROJECT))
    finally:
        os.chdir(cwd)
