"""iLab cross-check (src/ilab_client.py, src/ilab_check.py), offline.

The iLab bundles below copy the shape of real API responses (grid values are
JSON strings, column titles live in the field's ``default``) with made-up
names and barcodes.
"""
import json
import os

import openpyxl

from ilab_check import ERROR, INFO, WARN, compare_order, load_workbook, main, run_check
from ilab_client import form_summary, parse_grid

BARCODE_LIST_HEADER = "Sample,Index,i7 Barcode,i5 Barcode (MiSeq), i5 Barcode (NovaSeq v1.5)"
GRID_LIB_HEADER = ("library name,concentration (ng/ul),volume (ul),library size (bp),# of Reads (M),"
                   "index name (i7/i5),i7 Barcode Seq for sample sheet,i5 Barcode Seq F (MiSeq),"
                   " i5 RC (NovaSeq v1.5/ X plus/MiSeq i100)),library type,library prep kit,Organism,comments")


def _grid(identifier, header, rows):
    return {"identifier": identifier, "type": "handsontable_grid", "default": header,
            "value": json.dumps(rows)}


def _bundle(fields, lab="Acme, Ann (UCI) Lab", email="ann@example.edu", attachments=()):
    return {
        "request": {"id": 1, "name": "0199I-01", "state": "processing", "service_name": "Illumina Sequencing",
                    "owner": {"email": email}, "lab": {"name": lab, "principal_investigators": []},
                    "attachments": [{"fileupload_file_name": a} for a in attachments]},
        "forms": [{"name": "form", "fields": fields}],
    }


def _summary(**kw):
    row = {"lane": "1", "group": "1", "order": "0199I-01", "lab": "AcmeA", "project": "AcmeA_RNAseq_2plex",
           "contact": "ann@example.edu", "masking": "", "tab": "Barcode List"}
    row.update(kw)
    return row


def _sample(name, i7, i5="", index_name="", project="AcmeA_RNAseq_2plex"):
    return {"order": "0199I-01", "name": name, "index_name": index_name, "i7": i7, "i5": i5,
            "project": project, "lane": "1", "group": "1", "lab": "AcmeA", "tab": "Barcode List"}


BARCODES = _grid("enter_label_here", BARCODE_LIST_HEADER, [
    ["S1", "UDI_1", "AAAACCCC", "GGGGTTTT", "AAAACCCC"],
    ["S2", "UDI_2", "CCCCGGGG", "TTTTAAAA", "TTTTAAAA"],
    [None, None, None, None, None],
])


def _checks(findings, severity=None):
    return [(f["check"], f["sample"]) for f in findings if severity is None or f["severity"] == severity]


# --- ilab_client ----------------------------------------------------------------

def test_parse_grid_uses_header_roles():
    rows = parse_grid(BARCODES)
    assert rows == [
        {"name": "S1", "index_name": "UDI_1", "i7": ["AAAACCCC"], "i5": ["GGGGTTTT", "AAAACCCC"]},
        {"name": "S2", "index_name": "UDI_2", "i7": ["CCCCGGGG"], "i5": ["TTTTAAAA", "TTTTAAAA"]},
    ]


def test_index_name_column_mentioning_i7_i5_is_not_a_sequence():
    grid = _grid("grid_lib", GRID_LIB_HEADER,
                 [["Lib1", "2", "20", "400", "10", "N701/N501", "TAAGGCGA", "TAGATCGC", "GCGATCTA",
                   "RNA", "kit", "human", ""]])
    (row,) = parse_grid(grid)
    assert row["index_name"] == "N701/N501"
    assert row["i7"] == ["TAAGGCGA"] and row["i5"] == ["TAGATCGC", "GCGATCTA"]


def test_form_summary_collects_barcodes_samples_and_fields():
    s = form_summary(_bundle([BARCODES, {"identifier": "num_samp", "type": "string", "value": "2"}]))
    assert len(s["barcodes"]) == 2 and s["samples"] == ["S1", "S2"]
    assert s["fields"]["num_samp"] == "2" and s["owner_email"] == "ann@example.edu"


# --- compare_order ----------------------------------------------------------------

def test_clean_match_has_no_findings():
    ilab = form_summary(_bundle([BARCODES]))
    out = compare_order("0199I-01", [_summary()], [_sample("S1", "AAAACCCC", "AAAACCCC", "UDI_1"),
                                                   _sample("S2", "CCCCGGGG", "TTTTAAAA", "UDI_2")], ilab)
    assert out == []


def test_i5_accepted_in_either_orientation_and_trimmed():
    ilab = form_summary(_bundle([BARCODES]))
    # GGGGTTTT reverse-complemented is AAAACCCC; i7 trimmed to 6 still matches.
    out = compare_order("0199I-01", [_summary()], [_sample("S1", "AAAACC", "GGGGTTTT")], ilab)
    assert _checks(out, ERROR) == []


def test_barcode_typo_is_an_error():
    ilab = form_summary(_bundle([BARCODES]))
    out = compare_order("0199I-01", [_summary()], [_sample("S1", "AAAACCCA", "AAAACCCC")], ilab)
    assert ("i7", "S1") in _checks(out, ERROR)


def test_loose_names_match():
    ilab = form_summary(_bundle([_grid("enter_label_here", BARCODE_LIST_HEADER,
                                       [["90+ WTA-L1", "i7.1", "AAAACCCC", "", ""]])]))
    out = compare_order("0199I-01", [_summary()], [_sample("90plus_WTA_L1", "AAAACCCC")], ilab)
    assert _checks(out, WARN) == [] and _checks(out, ERROR) == []


def test_separators_in_names_are_ignored():
    ilab = form_summary(_bundle([_grid("enter_label_here", BARCODE_LIST_HEADER,
                                       [["Reference 3", "i7.1", "AAAACCCC", "", ""]])]))
    out = compare_order("0199I-01", [_summary()], [_sample("Reference3", "AAAACCCC")], ilab)
    assert out == []


def test_lab_mismatch_reported_once_per_lab_id():
    ilab = form_summary(_bundle([BARCODES], lab="Other, Olga (UCI) Lab"))
    rows = [_summary(lab="SequA", lane=str(n), project=f"P_Lane{n}") for n in (1, 2, 3)]
    out = compare_order("0199I-01", rows, [_sample("S1", "AAAACCCC")], ilab)
    labs = [f for f in out if f["check"] == "lab"]
    assert len(labs) == 1 and "lane 3 group 1 P_Lane3" in labs[0]["message"]


def test_duplicate_ilab_names_pick_the_row_with_matching_barcodes():
    grid = _grid("enter_label_here", BARCODE_LIST_HEADER, [
        ["Con", "UDI_1", "AAAACCCC", "", "GGGGTTTT"],
        ["Con", "UDI_2", "CCCCGGGG", "", "TTTTAAAA"],
    ])
    ilab = form_summary(_bundle([grid]))
    out = compare_order("0199I-01", [_summary()], [_sample("Con", "CCCCGGGG", "TTTTAAAA")], ilab)
    assert _checks(out, ERROR) == []


def test_renamed_sample_found_by_barcode():
    ilab = form_summary(_bundle([BARCODES]))
    out = compare_order("0199I-01", [_summary()], [_sample("Other", "CCCCGGGG", "TTTTAAAA")], ilab)
    assert ("sample name", "Other") in _checks(out, WARN)


def test_suffix_only_rename_is_info():
    ilab = form_summary(_bundle([BARCODES]))
    out = compare_order("0199I-01", [_summary()], [_sample("S2_ATAC", "CCCCGGGG", "TTTTAAAA")], ilab)
    assert ("sample name", "S2_ATAC") in _checks(out, INFO)


def test_wrong_order_id_collapses_to_one_error_and_lab_warning():
    ilab = form_summary(_bundle([BARCODES], lab="Other, Olga (UCI) Lab"))
    rows = [_sample(f"Y{i}", seq, project="YokoK_X") for i, seq in
            enumerate(["ACGTACGT", "TGCATGCA", "GATCGATC", "CTAGCTAG", "AACCGGTT"])]
    out = compare_order("0199I-01", [_summary(lab="YokoK", project="YokoK_X")], rows, ilab)
    errors = [f for f in out if f["severity"] == ERROR]
    assert len(errors) == 1 and "5 of 5 samples of YokoK_X" in errors[0]["message"]
    assert any(f["check"] == "lab" for f in out if f["severity"] == WARN)


def test_lab_id_with_spaced_surname_matches():
    ilab = form_summary(_bundle([BARCODES], lab="La Spada, Al (UCI) Lab"))
    out = compare_order("0199I-01", [_summary(lab="LaSpA")], [_sample("S1", "AAAACCCC")], ilab)
    assert not any(f["check"] == "lab" for f in out)


def test_attachment_only_order_is_flagged_for_hand_check():
    ilab = form_summary(_bundle([], attachments=["0199I-01_samples.xlsx"]))
    out = compare_order("0199I-01", [_summary()], [_sample("S1", "AAAACCCC")], ilab)
    assert [f["check"] for f in out] == ["barcodes"]
    assert "0199I-01_samples.xlsx" in out[0]["message"]


def test_missing_request_is_an_error():
    out = compare_order("0199I-01", [_summary()], [], None)
    assert out[0]["severity"] == ERROR and out[0]["check"] == "request"


def test_split_order_leftovers_are_info():
    ilab = form_summary(_bundle([BARCODES]))
    out = compare_order("0199I-01", [_summary()], [_sample("S1", "AAAACCCC")], ilab)
    assert ("sample", "S2") in _checks(out, INFO)


# --- workbook + CLI -----------------------------------------------------------------

def _write_workbook(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append([])
    ws.append(["Lane", "Gr", "Order ID", "Lab ID", "Project Name", "Contact (E-mail)", "Multiplex Library",
               "Index", "Sample sheet tab", None, "Masking"])
    ws.append([1, 1, "0199I-01", "AcmeA", "AcmeA_RNAseq_2plex", "ann@example.edu", "Yes", "Dual",
               "Barcode List", None, "R1:151, I1:8, I2:8, R2:151"])
    ws.append([1, 2, "0199I-02", "BetaB", "BetaB_10x", "bo@example.edu", "Yes", "Dual", "10x Dual Index"])
    bl = wb.create_sheet("Barcode List")
    bl.append([])
    bl.append(["Lane", "Group", "Order ID", "LabID", "Contact", "Project name", "Sample Name", "Index Name",
               "i7 Barcode Sequence", "i5 Barcode Sequence"])
    bl.append([1, 1, "0199I-01", "AcmeA", "ann@example.edu", "AcmeA_RNAseq_2plex", "S1", "UDI_1",
               "AAAACCCC", "AAAACCCC"])
    bl.append([None, None, None, None, None, None, "S2", "UDI_2", "CCCCGGGG", "TTTTAAAA"])
    tx = wb.create_sheet("10x Dual Index")
    tx.append(["[Data]"])
    tx.append(["Lane", "Sample_ID", "Sample_Name", "index", "index2", "Sample_Project", "Lane", "group"])
    tx.append([1, "B1", "", "ACGTACGTAC", "TGCATGCATG", "BetaB_10x", 1, 2])
    wb.save(path)


def test_load_workbook_fills_down_and_maps_iem_tab_orders(tmp_path):
    path = os.path.join(tmp_path, "run.xlsx")
    _write_workbook(path)
    summary, samples = load_workbook(path)
    assert [s["order"] for s in summary] == ["0199I-01", "0199I-02"]
    by_name = {s["name"]: s for s in samples}
    assert by_name["S2"]["order"] == "0199I-01"           # filled down
    assert by_name["B1"]["order"] == "0199I-02"           # Sample_ID fallback, order from Summary


def test_run_check_and_offline_cli_write_report(tmp_path):
    path = os.path.join(tmp_path, "run.xlsx")
    _write_workbook(path)
    cache = os.path.join(tmp_path, "cache")
    os.makedirs(cache)
    with open(os.path.join(cache, "0199I-01.json"), "w") as fh:
        json.dump(_bundle([BARCODES]), fh)
    out = os.path.join(tmp_path, "report.xlsx")
    assert main([path, "--offline", "--cache-dir", cache, "--out", out,
                 "--clipboard-cache", os.path.join(tmp_path, "none.json")]) == 0
    rows = list(openpyxl.load_workbook(out).active.iter_rows(values_only=True))
    assert rows[0][0] == "severity"
    assert ("error", "0199I-02") in {(r[0], r[1]) for r in rows[1:]}   # not in cache -> no request
    summary, samples = load_workbook(path)
    ok = run_check(summary, samples, lambda o: form_summary(_bundle([BARCODES])) if o == "0199I-01" else None)
    assert any(f["order"] == "0199I-01" and f["check"] == "ok" for f in ok)


def _without_env(*names):
    """Unset names; returns a function that restores them."""
    saved = {n: os.environ.pop(n) for n in names if n in os.environ}
    return lambda: os.environ.update(saved)


def test_clipboard_alone_runs_without_ilab(tmp_path):
    """No ILAB_TOKEN: the iLab part is skipped, the clipboard part still reports."""
    restore = _without_env("ILAB_TOKEN")
    try:
        path = os.path.join(tmp_path, "run.xlsx")
        _write_workbook(path)
        clip = os.path.join(tmp_path, "clip.csv")
        with open(clip, "w") as fh:
            fh.write("Virtual Clipboard\n\nNo.,Date Received,Lab ID,User Name,Order ID,# of Samples,Sequencer,"
                     "# of Reads (M),Date Done\n"
                     "2,12/02/26,AcmeA,Ann,0199I-01,2,Novaseq X Plus,800,\n")
        out = os.path.join(tmp_path, "report.xlsx")
        assert main([path, "--clipboard", clip, "--out", out, "--cache-dir", os.path.join(tmp_path, "c")]) == 0
    finally:
        restore()
    rows = list(openpyxl.load_workbook(out).active.iter_rows(values_only=True))
    assert rows[0][5] == "iLab / clipboard"
    got = {(r[0], r[1], r[3]) for r in rows[1:]}
    assert ("warn", "0199I-02", "clipboard") in got        # not logged at intake
    assert ("info", "0199I-01", "clipboard") in got        # found, no problems
    assert not any(r[1] == "0199I-01" and r[0] != "info" for r in rows[1:])


def test_no_source_at_all_exits_2(tmp_path):
    restore = _without_env("ILAB_TOKEN", "CLIPBOARD_URL", "CLIPBOARD_TOKEN")
    try:
        path = os.path.join(tmp_path, "run.xlsx")
        _write_workbook(path)
        assert main([path, "--out", os.path.join(tmp_path, "r.xlsx"),
                     "--clipboard-cache", os.path.join(tmp_path, "clip.json")]) == 2
    finally:
        restore()
