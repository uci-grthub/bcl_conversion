"""Virtual Clipboard reader and per-order check (src/clipboard.py), offline.

Identical in bcl_conversion and novaseqx_onboard. Rows copy the 'Illumina' tab's
layout (title rows, then the header) with made-up labs and orders.
"""
import json
import os

import openpyxl

import clipboard
from clipboard import INFO, WARN

HEADER = ["No.", "Date Received", "Lab ID", "User Name", "Order ID", "# of Samples", "Sequencer",
          "# of Reads (M)", "Date Done", "Rec'd Tech."]
ROWS = [
    ["Virtual Clipboard"], [],
    HEADER,
    ["4", "12/16/26", "AcmeA", "Ann", "0199I-03 AcmeA", "20+10", "Novaseq X plus", "1600", "", "KS"],
    ["3", "12/15/26", "BetaB", "Bo", "0199I-02", "2", "Miseq i100", "", "", "KS"],
    ["2", "2026-12-14", "", "Ann", "0199I-01_AcmeA", "2", "Novaseq X Plus", "800", "", "KS"],
    ["1", "12/1/26", "Old", "", "", "", "", "", "", ""],          # no Order ID: skipped
]


def _raises(fn, match=""):
    try:
        fn()
    except clipboard.ClipboardError as e:
        assert match in str(e), e
        return
    raise AssertionError("no ClipboardError")


def _by():
    return clipboard.index(clipboard.parse(ROWS))


def _summary(order, lab):
    return {"lane": "1", "group": "1", "order": order, "lab": lab, "project": f"{lab}_x"}


def _rows(order, *names):
    return [{"order": order, "name": n} for n in names]


def test_parse_reads_header_dates_labs_and_pooled_counts():
    its = clipboard.parse(ROWS)
    assert [i["orders"] for i in its] == [["0199I-03"], ["0199I-02"], ["0199I-01"]]
    first, _, last = its
    assert (first["row"], first["date"], first["samples"], first["xplus"]) == (4, "2026-12-16", 30, True)
    assert (last["lab"], last["date"]) == ("AcmeA", "2026-12-14")    # Lab ID blank: from the order cell
    _raises(lambda: clipboard.parse([["no", "header"]]))


def test_clean_order_is_a_single_info():
    out = clipboard.check_order("0199I-01", [_summary("0199I-01", "AcmeA")], _rows("0199I-01", "S1", "S2"), _by())
    assert [(f["severity"], f["check"]) for f in out] == [(INFO, "clipboard")]
    assert "800 M reads" in out[0]["message"]


def test_missing_order_wrong_lab_and_sequencer_warn():
    by = _by()
    assert clipboard.check_order("0199I-09", [], [], by)[0]["severity"] == WARN
    out = clipboard.check_order("0199I-02", [_summary("0199I-02", "GammaG")], _rows("0199I-02", "a", "b"), by)
    checks = {(f["severity"], f["check"]) for f in out}
    assert (WARN, "clipboard lab") in checks and (WARN, "clipboard sequencer") in checks


def test_sample_count_is_info_and_sums_pools():
    by = _by()
    same = clipboard.check_order("0199I-03", [_summary("0199I-03", "AcmeA")],
                                 _rows("0199I-03", *[f"S{i}" for i in range(30)]), by)
    assert "clipboard count" not in {f["check"] for f in same}
    off = clipboard.check_order("0199I-03", [_summary("0199I-03", "AcmeA")], _rows("0199I-03", "S1"), by)
    assert (INFO, "clipboard count") in {(f["severity"], f["check"]) for f in off}


def test_load_json_csv_xlsx_round_trip(tmp_path):
    j = os.path.join(tmp_path, "clip.json")
    clipboard.save(ROWS, j)
    assert clipboard.load(j)[2] == HEADER
    c = os.path.join(tmp_path, "clip.csv")
    with open(c, "w") as fh:
        fh.write("\n".join(",".join(r) for r in ROWS))
    assert clipboard.parse(clipboard.load(c)) == clipboard.parse(ROWS)
    x = os.path.join(tmp_path, "clip.xlsx")
    wb = openpyxl.Workbook()
    wb.active.title = "Other"
    ws = wb.create_sheet("Illumina")
    for r in ROWS:
        ws.append(r)
    wb.save(x)
    assert [i["orders"] for i in clipboard.parse(clipboard.load(x))] == [["0199I-03"], ["0199I-02"], ["0199I-01"]]


def test_fetch_posts_token_and_reports_errors():
    seen = {}

    class Resp:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return self.body.encode()

    def fake(body):
        def urlopen(req, timeout):
            seen["url"], seen["data"] = req.full_url, req.data
            return Resp(body)
        return urlopen

    real, env = clipboard.urllib.request.urlopen, os.environ.pop("CLIPBOARD_URL", None)
    try:
        clipboard.urllib.request.urlopen = fake(json.dumps({"ok": True, "rows": [["a", 1.0]]}))
        assert clipboard.fetch("https://x/exec", "s3cret") == [["a", "1"]]
        assert seen["url"] == "https://x/exec" and seen["data"] == b"token=s3cret"  # token in the body, not the URL
        clipboard.urllib.request.urlopen = fake(json.dumps({"ok": False, "error": "forbidden"}))
        _raises(lambda: clipboard.fetch("https://x/exec", "bad"), "forbidden")
        clipboard.urllib.request.urlopen = fake("<html>Sign in</html>")
        _raises(lambda: clipboard.fetch("https://x/exec", "s3cret"), "Anyone")
        _raises(clipboard.fetch, "not set")
    finally:
        clipboard.urllib.request.urlopen = real
        if env is not None:
            os.environ["CLIPBOARD_URL"] = env
