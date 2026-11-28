"""bcl_project_done refreshes out-of-date lane Reports, not only missing ones.

Only the alphabetically first project of a lane bulk-copies the lane-level
Reports. Reported case (xR131 lane 4): after reconverting the lane, only the
second project (LeeG) was rerun, so the bulk copy never happened, and the
self-heal fired only when Demultiplex_Stats.csv was missing. The previous
conversion's stats stayed in output/lane4/Reports, showing sample A7 with 0
reads; the low-reads alert, read counts and the order report all used them.
"""
import os

from _helpers import Stub, load_rule_body, load_workflow_defs_helpers

_helpers = load_workflow_defs_helpers()
lane_reports_need_refresh = _helpers["lane_reports_need_refresh"]
refresh_dir_atomic = _helpers["refresh_dir_atomic"]

PRIMARY = "KvonE_EKSE_2plex"
SECOND = "LeeG_DNAseq_D_algonquin"
NEW_PRIMARY = "KvonE_1126I-01_xR131_L4_G1"
NEW_SECOND = "LeeG_1126I-25_xR131_L4_G2"
OLD_STATS = "Lane,SampleID,Sample_Project,# Reads\n4,A7,LeeG_DNAseq_D_algonquin,0\n"
NEW_STATS = "Lane,SampleID,Sample_Project,# Reads\n4,A7,LeeG_DNAseq_D_algonquin,45695479\n"


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


def _read(path):
    with open(path) as fh:
        return fh.read()


def test_missing_dest_needs_refresh(tmp_path):
    _write(os.path.join(tmp_path, "src/Demultiplex_Stats.csv"), NEW_STATS)
    assert lane_reports_need_refresh(os.path.join(tmp_path, "src"), os.path.join(tmp_path, "dst"))


def test_stale_dest_needs_refresh(tmp_path):
    _write(os.path.join(tmp_path, "src/Demultiplex_Stats.csv"), NEW_STATS)
    _write(os.path.join(tmp_path, "dst/Demultiplex_Stats.csv"), OLD_STATS)
    assert lane_reports_need_refresh(os.path.join(tmp_path, "src"), os.path.join(tmp_path, "dst"))


def test_identical_dest_is_left_alone(tmp_path):
    _write(os.path.join(tmp_path, "src/Demultiplex_Stats.csv"), NEW_STATS)
    _write(os.path.join(tmp_path, "dst/Demultiplex_Stats.csv"), NEW_STATS)
    assert not lane_reports_need_refresh(os.path.join(tmp_path, "src"), os.path.join(tmp_path, "dst"))


def test_no_staging_stats_never_refreshes(tmp_path):
    """Staging may already be cleaned up; the delivered copy must then be kept."""
    _write(os.path.join(tmp_path, "dst/Demultiplex_Stats.csv"), OLD_STATS)
    assert not lane_reports_need_refresh(os.path.join(tmp_path, "src"), os.path.join(tmp_path, "dst"))


def test_refresh_copies_tree_and_leaves_no_temp_files(tmp_path):
    _write(os.path.join(tmp_path, "src/Demultiplex_Stats.csv"), NEW_STATS)
    _write(os.path.join(tmp_path, "src/sub/Top_Unknown_Barcodes.csv"), "x\n")
    _write(os.path.join(tmp_path, "dst/Demultiplex_Stats.csv"), OLD_STATS)
    _write(os.path.join(tmp_path, "dst/only_in_dest.txt"), "keep\n")

    assert refresh_dir_atomic(os.path.join(tmp_path, "src"), os.path.join(tmp_path, "dst")) == 2

    assert _read(os.path.join(tmp_path, "dst/Demultiplex_Stats.csv")) == NEW_STATS
    assert _read(os.path.join(tmp_path, "dst/sub/Top_Unknown_Barcodes.csv")) == "x\n"
    assert _read(os.path.join(tmp_path, "dst/only_in_dest.txt")) == "keep\n"
    leftovers = [f for _, _, fs in os.walk(os.path.join(tmp_path, "dst")) for f in fs if ".tmp." in f]
    assert leftovers == []


# --- the shipped rule body, on the reported scenario ---------------------------

def _run_project_done(tmp_path, new_project):
    os.chdir(tmp_path)
    # Reconverted lane in staging: new stats, and the rerun project's dir.
    _write(".output/lane4/Reports/Demultiplex_Stats.csv", NEW_STATS)
    _write(f".output/lane4/{SECOND}/xR131-L4-G2-P011-GAGATAC-TCTACTCT-R1.fastq.gz", "reads")
    open(".output/lane4/.done", "w").close()
    # Delivered tree from the previous conversion.
    _write("output/lane4/Reports/Demultiplex_Stats.csv", OLD_STATS)
    _write(f"output/lane4/{NEW_PRIMARY}/.project_done", "")
    _write("logs/lane4/orientation_decision_lane4.json", "{}")

    body = load_rule_body("bcl_project_done", "rule check_low_reads:")
    namespace = dict(_helpers)
    pairs = [("lane4", PRIMARY), ("lane4", SECOND)]
    namespace.update({
        "input": Stub(done=".output/lane4/.done",
                      decision="logs/lane4/orientation_decision_lane4.json"),
        "output": Stub(sentinel=f"output/lane4/{new_project}/.project_done"),
        "log": [f"logs/lane4/bcl_project_done_lane4_{new_project}.log"],
        "wildcards": Stub(config_id="lane4", project=new_project),
        "PROJECT_RENAME_MAP_INV": {("lane4", NEW_PRIMARY): PRIMARY, ("lane4", NEW_SECOND): SECOND},
        "_CONFIG_PROJECT_PAIRS_RAW": pairs,
        "CONFIG_PROJECT_PAIRS": [("lane4", NEW_PRIMARY), ("lane4", NEW_SECOND)],
        "_effective_keep": set(),
        "project_keeps_index_reads": lambda config_id, project: True,
    })
    exec(compile(body, "<bcl_project_done>", "exec"), namespace)


def test_rerunning_only_a_non_primary_project_refreshes_stats(tmp_path):
    cwd = os.getcwd()
    try:
        _run_project_done(tmp_path, NEW_SECOND)

        assert _read("output/lane4/Reports/Demultiplex_Stats.csv") == NEW_STATS
        assert os.path.isfile(f"output/lane4/{NEW_SECOND}/xR131-L4-G2-P011-GAGATAC-TCTACTCT-R1.fastq.gz")
        log = _read(f"logs/lane4/bcl_project_done_lane4_{NEW_SECOND}.log")
        assert "out of date" in log
    finally:
        os.chdir(cwd)
