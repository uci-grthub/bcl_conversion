#!/usr/bin/env python
"""Cross-check the metadata workbook against the iLab request forms.

For every Order ID in the workbook's Summary tab, fetch the iLab request of the
same name and compare what the customer submitted with what staff typed in:
sample names, index names, i7 and i5 sequences, contact email and lab. Each
order is also looked up on the Virtual Clipboard (src/clipboard.py): logged at
intake, same Lab ID, for the NovaSeq X Plus, sample count.

Report-only: findings go to the console and to an .xlsx; the exit code is 0
whatever is found. It is 2 when neither iLab nor the clipboard can be read
(or iLab fails mid-check), or on a bad argument (argparse). Either source alone
is enough: the other is skipped with a note.

    pixi run ilab-check                      # workbook from snakemake_config_project.yaml
    pixi run ilab-check metadata/run.xlsx
    pixi run ilab-check -- --offline         # reuse metadata/ilab/*.json + metadata/clipboard.json
    pixi run ilab-check -- --clipboard clip.xlsx   # clipboard from a download, not the web app
"""
import argparse
import json
import os
import re
import sys

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import clipboard  # noqa: E402
from ilab_client import ILabClient, ILabError, form_summary  # noqa: E402
from naming import dragen_safe_name  # noqa: E402

ERROR, WARN, INFO = "error", "warn", "info"
_SEQ_RE = re.compile(r"^[ACGTN]+$")
_RC = str.maketrans("ACGTN", "TGCAN")


# --- Workbook -------------------------------------------------------------------

def _text(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    return "" if s.lower() in ("none", "nan") else s


def _seq(v):
    s = re.sub(r"\s+", "", _text(v)).upper()
    return s if _SEQ_RE.match(s) else ""


def _col(header, *names):
    low = [h.lower() for h in header]
    for n in names:
        if n in low:
            return low.index(n)
    return None


_COLS = {
    "order": ("order id", "orderid"),
    "name": ("sample name", "sample_name"),
    "sample_id": ("sample_id",),
    "index_name": ("index name", "i7_index_id"),
    "i7": ("i7 barcode sequence", "index"),
    "i5": ("i5 barcode sequence", "index2"),
    "project": ("project name", "sample_project"),
    "lane": ("lane",),
    "group": ("group", "gr"),
    "lab": ("labid", "lab id"),
}
# Merged cells in the workbook leave these blank below the first row of a project.
_FILL_DOWN = ("order", "project", "lane", "group", "lab")


def _read_summary(ws_rows):
    for i, row in enumerate(ws_rows):
        header = [_text(x) for x in row]
        if "Lane" in header and _col(header, "order id") is not None:
            cols = {k: _col(header, *v) for k, v in {
                "lane": ("lane",), "group": ("gr", "group"), "order": ("order id",),
                "lab": ("lab id", "labid"), "project": ("project name",),
                "contact": ("contact (e-mail)", "contact", "email"),
                "masking": ("masking",), "tab": ("sample sheet tab",)}.items()}
            out, last = [], {}
            for r in ws_rows[i + 1:]:
                rec = {k: _text(r[c]) if c is not None and c < len(r) else "" for k, c in cols.items()}
                if not any(rec.values()):
                    continue
                for k in ("lane", "group", "order"):
                    rec[k] = rec[k] or last.get(k, "")
                last = rec
                if rec["order"]:
                    out.append(rec)
            return out
    return []


def _read_sample_tab(tab, ws_rows):
    """Sample rows of a Barcode List or IEM-style [Data] tab, or [] if neither."""
    for i, row in enumerate(ws_rows):
        header = [_text(x) for x in row]
        if "Lane" not in header or _col(header, "sample name", "sample_name", "sample_id") is None:
            continue
        cols = {k: _col(header, *v) for k, v in _COLS.items()}
        out, last = [], {}
        for r in ws_rows[i + 1:]:
            if r and _text(r[0]).startswith("["):
                break
            rec = {k: (_text(r[c]) if c is not None and c < len(r) else "") for k, c in cols.items()}
            rec["i7"], rec["i5"] = _seq(rec["i7"]), _seq(rec["i5"])
            rec["name"] = rec["name"] or rec.pop("sample_id")
            rec.pop("sample_id", None)
            for k in _FILL_DOWN:
                rec[k] = rec[k] or last.get(k, "")
            last = rec
            if rec["name"] or rec["i7"]:
                rec["tab"] = tab
                out.append(rec)
        return out
    return []


def load_workbook(path):
    """(summary rows, sample rows) from the metadata workbook."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    summary, samples = [], []
    for ws in wb.worksheets:
        rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
        if "summary" in ws.title.lower():
            summary.extend(_read_summary(rows))
        else:
            samples.extend(_read_sample_tab(ws.title, rows))
    wb.close()
    # Rows with no Order ID column (most IEM tabs): take it from the Summary,
    # by lane+group first, then by project name.
    by_lg = {(s["lane"], s["group"]): s["order"] for s in summary}
    by_proj = {_key(s["project"]): s["order"] for s in summary if s["project"]}
    for rec in samples:
        if not rec["order"]:
            rec["order"] = by_lg.get((rec["lane"], rec["group"])) or by_proj.get(_key(rec["project"]), "")
    return summary, samples


# --- Comparison -----------------------------------------------------------------

def _key(name):
    """Name compared loosely: case-folded, '+' as 'plus', separators (space - _ .) ignored."""
    return re.sub(r"[^a-z0-9]", "", dragen_safe_name(str(name).replace("+", "plus")).lower())


def _rc(s):
    return s.translate(_RC)[::-1]


def _seq_match(a, b):
    """Equal over the shorter length (workbooks often trim 10-mers to 8)."""
    n = min(len(a), len(b))
    return n >= 6 and a[:n] == b[:n]


def _i7_ok(w, ilab_row):
    return any(_seq_match(w, s) for s in ilab_row["i7"])


def _i5_ok(w, ilab_row):
    """(matches, orientation) with orientation 'as submitted' or 'reverse complement'."""
    if any(_seq_match(w, s) for s in ilab_row["i5"]):
        return True, "as submitted"
    if any(_seq_match(w, _rc(s)) for s in ilab_row["i5"]):
        return True, "reverse complement"
    return False, ""


def _pair_ok(w, row):
    if not w["i7"] or not _i7_ok(w["i7"], row):
        return False
    if w["i5"] and row["i5"]:
        return _i5_ok(w["i5"], row)[0]
    return True


def _finding(sev, order, check, msg, sample="", workbook="", ilab=""):
    return {"severity": sev, "order": order, "sample": sample, "check": check,
            "workbook": workbook, "ilab": ilab, "message": msg}


def _emails(text):
    return {e.lower() for e in re.findall(r"[\w.+-]+@[\w.-]+", text or "")}


def _short_list(names, n=5):
    names = list(names)
    more = f" (+{len(names) - n} more)" if len(names) > n else ""
    return ", ".join(names[:n]) + more


def _pick(cands, w):
    """The iLab row among same-named candidates whose barcodes match w, else the first."""
    for r in cands:
        if w["i7"] and _pair_ok(w, r):
            return r
    return cands[0]


def compare_order(order, summary_rows, wb_rows, ilab):
    """Findings for one order. ilab is form_summary() output, or None if absent."""
    out = []
    if ilab is None:
        return [_finding(ERROR, order, "request", f"No iLab request named {order}")]

    if ilab["state"] in ("canceled", "cancelled", "rejected"):
        out.append(_finding(WARN, order, "request", f"iLab request state is {ilab['state']}",
                            ilab=ilab["state"]))

    contacts = set().union(*(_emails(s["contact"]) for s in summary_rows)) if summary_rows else set()
    if ilab["owner_email"] and contacts and ilab["owner_email"] not in contacts:
        out.append(_finding(INFO, order, "contact", "iLab requester email not in Summary contacts",
                            workbook=", ".join(sorted(contacts)), ilab=ilab["owner_email"]))

    lab_text = re.sub(r"[^a-z]", "", " ".join([ilab["lab_name"]] + ilab["pi_names"]).lower())
    for lab in dict.fromkeys(s["lab"] for s in summary_rows if s["lab"]):
        # Lab IDs are the PI's surname plus first initial: LaSpA -> "laspa" in "La Spada, Albert".
        stem = re.sub(r"[^a-z]", "", re.sub(r"[A-Z]$", "", lab).lower())
        if stem and lab_text and stem not in lab_text:
            where = "; ".join(f"lane {s['lane']} group {s['group']} {s['project']}"
                              for s in summary_rows if s["lab"] == lab)
            out.append(_finding(WARN, order, "lab",
                                f"Lab ID does not match iLab lab/PI ({where}); wrong Order ID?",
                                workbook=lab, ilab=ilab["lab_name"]))

    # De-duplicate: one project can sit in several lanes.
    seen, rows = set(), []
    for r in wb_rows:
        k = (_key(r["name"]), r["i7"], r["i5"])
        if k not in seen:
            seen.add(k)
            rows.append(r)

    bc = ilab["barcodes"]
    if not bc:
        where = f" Attachments: {', '.join(ilab['attachments'])}" if ilab["attachments"] else ""
        out.append(_finding(INFO, order, "barcodes",
                            "No barcode table in the iLab form; check sequences by hand." + where))

    by_name = {}
    for row in bc:
        if row["name"]:
            by_name.setdefault(_key(row["name"]), []).append(row)
    ilab_names = {_key(n) for n in ilab["samples"]}
    used = set()
    missing = {}  # project -> [(label, barcodes, reason)]

    for w in rows:
        label = w["name"] or w["i7"]
        bcs = f"{w['i7']}+{w['i5']}".strip("+")
        cands = by_name.get(_key(w["name"])) if w["name"] else None
        hit = _pick(cands, w) if cands else None
        if hit is None and bc and w["i7"]:
            hit = next((r for r in bc if _pair_ok(w, r)), None)
            if hit is not None and w["name"] and hit["name"] and _key(hit["name"]) != _key(w["name"]):
                a, b = _key(w["name"]), _key(hit["name"])
                # "M11" vs "M11_VDJ": staff added or dropped a suffix; worth seeing, not alarming.
                sev = INFO if (a in b or b in a) else WARN
                out.append(_finding(sev, order, "sample name",
                                    "Barcodes match an iLab row with a different name",
                                    label, w["name"], hit["name"]))
        if hit is None:
            if w["name"] and _key(w["name"]) in ilab_names:
                if bc:
                    out.append(_finding(ERROR, order, "barcode",
                                        "Sample is in iLab but its barcodes are not", label, bcs))
            elif bc or (w["name"] and ilab_names):
                missing.setdefault(w["project"], []).append((label, bcs))
            continue
        used.add(id(hit))
        if w["i7"] and hit["i7"] and not _i7_ok(w["i7"], hit):
            out.append(_finding(ERROR, order, "i7", "i7 differs from iLab", label,
                                w["i7"], " / ".join(hit["i7"])))
        if w["i5"] and hit["i5"]:
            if not _i5_ok(w["i5"], hit)[0]:
                out.append(_finding(ERROR, order, "i5", "i5 differs from iLab (either orientation)",
                                    label, w["i5"], " / ".join(hit["i5"])))
        elif w["i5"] and not hit["i5"] and hit["i7"]:
            out.append(_finding(WARN, order, "i5", "Workbook has an i5; iLab row has none",
                                label, w["i5"]))
        elif hit["i5"] and not w["i5"] and w["i7"]:
            out.append(_finding(WARN, order, "i5", "iLab row has an i5; workbook has none",
                                label, "", " / ".join(hit["i5"])))
        wi, ii = _key(w["index_name"]), _key(hit["index_name"])
        if wi and ii and wi != ii:
            out.append(_finding(INFO, order, "index name", "Index name differs", label,
                                w["index_name"], hit["index_name"]))

    # Workbook samples absent from iLab: one row per sample when few, else one per project.
    sev = ERROR if bc else WARN
    what = "Sample/barcodes not found in iLab request" if bc else "Sample name not found in iLab request"
    for project, items in missing.items():
        if len(items) <= 3:
            for label, bcs in items:
                out.append(_finding(sev, order, "sample", what, label, bcs if bc else label))
        else:
            share = f"{len(items)} of {sum(1 for r in rows if r['project'] == project)}"
            out.append(_finding(sev, order, "sample",
                                f"{share} samples of {project or 'this order'} not found in iLab "
                                f"request; wrong Order ID or names changed?",
                                _short_list(i[0] for i in items)))

    if rows:
        extra = [r for r in bc if id(r) not in used and r["name"]
                 and not any(_key(r["name"]) == _key(w["name"]) for w in rows)
                 and not any(_pair_ok(w, r) for w in rows if w["i7"])]
        # Orders are often split across runs, so leftovers are expected when some rows matched.
        sev = INFO if used else WARN
        if len(extra) <= 3:
            for r in extra:
                out.append(_finding(sev, order, "sample", "In iLab, not in workbook", r["name"], "",
                                    f"{'/'.join(r['i7'])}+{'/'.join(r['i5'])}".strip("+")))
        else:
            out.append(_finding(sev, order, "sample",
                                f"{len(extra)} iLab rows not in this workbook (order split across runs?)",
                                _short_list(r["name"] for r in extra)))
    else:
        out.append(_finding(WARN, order, "sample", "Order has no sample rows in the workbook"))

    n = ilab["fields"].get("num_samp", "")
    if n.isdigit() and rows and int(n) != len(rows) and not bc:
        out.append(_finding(INFO, order, "count", "Sample count differs from iLab 'Number of Samples'",
                            workbook=str(len(rows)), ilab=n))
    # 10x single-index samples have four rows each and would repeat every finding.
    return list({tuple(f.values()): f for f in out}.values())


def run_check(summary, samples, fetch, clip=None):
    """All findings. fetch(order_id) -> form_summary dict or None; fetch=None skips iLab.
    clip: clipboard.index() of the Virtual Clipboard, or None to skip it."""
    orders = list(dict.fromkeys(s["order"] for s in summary))
    findings = []
    for order in orders:
        srows = [s for s in summary if s["order"] == order]
        wrows = [r for r in samples if r["order"] == order]
        if fetch is not None:
            ilab = fetch(order)
            res = compare_order(order, srows, wrows, ilab)
            if not any(f["severity"] in (ERROR, WARN) for f in res):
                res.append(_finding(INFO, order, "ok",
                                    f"{len(wrows)} workbook rows match iLab ({len(ilab['barcodes']) if ilab else 0} barcode rows)"))
            findings.extend(res)
        if clip is not None:
            findings.extend(clipboard.check_order(order, srows, wrows, clip))
    orphan = sorted({r["order"] for r in samples} - set(orders) - {""})
    for o in orphan:
        tabs = sorted({r["tab"] for r in samples if r["order"] == o})
        findings.append(_finding(WARN, o, "summary",
                                 f"Order ID on sample tab(s) {', '.join(tabs)} but not in Summary"))
    unassigned = [r for r in samples if not r["order"]]
    if unassigned:
        tabs = sorted({r["tab"] for r in unassigned})
        findings.append(_finding(WARN, "", "order", f"{len(unassigned)} sample rows have no Order ID "
                                 f"(tabs: {', '.join(tabs)})"))
    return findings


# --- CLI --------------------------------------------------------------------------

def _default_metadata():
    try:
        import yaml
        with open("snakemake_config_project.yaml") as fh:
            return (yaml.safe_load(fh) or {}).get("metadata")
    except Exception:
        return None


def _offline_fetch(cache_dir):
    def fetch(order):
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", order)
        p = os.path.join(cache_dir, f"{safe}.json")
        if not os.path.exists(p):
            return None
        with open(p) as fh:
            return form_summary(json.load(fh))
    return fetch


def _load_clipboard(args):
    """clipboard.index() of the Virtual Clipboard, or None (with a note) when unavailable."""
    try:
        if args.clipboard:
            rows = clipboard.load(args.clipboard)
        elif args.offline:
            if not os.path.exists(args.clipboard_cache):
                print(f"Clipboard check skipped: no saved copy at {args.clipboard_cache}")
                return None
            rows = clipboard.load(args.clipboard_cache)
        else:
            rows = clipboard.fetch()
            clipboard.save(rows, args.clipboard_cache)
        return clipboard.index(clipboard.parse(rows))
    except (clipboard.ClipboardError, OSError) as e:
        print(f"Clipboard check skipped: {e}")
        return None


def write_report(findings, out_path):
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "iLab check"
    cols = ["severity", "order", "sample", "check", "workbook", "ilab", "message"]
    ws.append([c if c != "ilab" else "iLab / clipboard" for c in cols])
    rank = {ERROR: 0, WARN: 1, INFO: 2}
    for f in sorted(findings, key=lambda f: (rank[f["severity"]], f["order"], f["sample"])):
        ws.append([f[c] for c in cols])
    for col, width in zip("ABCDEFG", (9, 11, 28, 12, 28, 28, 60)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(out_path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("metadata_file", nargs="?", default=_default_metadata())
    ap.add_argument("--out", help="report path (default results/ilab_check_<workbook>.xlsx)")
    ap.add_argument("--cache-dir", default="metadata/ilab",
                    help="where raw iLab responses are saved / read with --offline")
    ap.add_argument("--offline", action="store_true",
                    help="use --cache-dir and --clipboard-cache only, no API calls")
    ap.add_argument("--clipboard", metavar="FILE",
                    help="Virtual Clipboard from a saved .json/.csv/.xlsx instead of the web app")
    ap.add_argument("--clipboard-cache", default="metadata/clipboard.json",
                    help="where the clipboard is saved / read with --offline")
    args = ap.parse_args(argv)
    if not args.metadata_file or not os.path.exists(args.metadata_file):
        ap.error(f"metadata workbook not found: {args.metadata_file}")

    summary, samples = load_workbook(args.metadata_file)
    if not summary:
        print("No Order IDs found in the Summary tab; nothing to check.")
        return 0

    fetch = None
    if args.offline:
        fetch = _offline_fetch(args.cache_dir)
    else:
        try:
            client = ILabClient(cache_dir=args.cache_dir)

            def fetch(order):
                bundle = client.fetch_order(order)
                return form_summary(bundle) if bundle else None
        except ILabError as e:
            print(f"iLab check skipped: {e}")
    clip = _load_clipboard(args)
    if fetch is None and clip is None:
        return 2

    try:
        findings = run_check(summary, samples, fetch, clip)
    except ILabError as e:
        print(f"iLab check failed: {e}")
        return 2

    stem = os.path.splitext(os.path.basename(args.metadata_file))[0]
    out = args.out or os.path.join("results", f"ilab_check_{stem}.xlsx")
    write_report(findings, out)

    counts = {s: sum(f["severity"] == s for f in findings) for s in (ERROR, WARN, INFO)}
    orders = len({s["order"] for s in summary})
    sources = " + ".join(n for n, on in (("iLab", fetch), ("clipboard", clip is not None)) if on)
    print(f"iLab check ({sources}): {orders} orders, {counts[ERROR]} errors, {counts[WARN]} warnings")
    for f in findings:
        if f["severity"] in (ERROR, WARN):
            src = "clipboard" if f["check"].startswith("clipboard") else "iLab"
            extra = " | ".join(x for x in (f["sample"], f"workbook={f['workbook']}" if f["workbook"] else "",
                                            f"{src}={f['ilab']}" if f["ilab"] else "") if x)
            print(f"  {f['severity'].upper():5} {f['order']:10} {f['message']}" + (f"  [{extra}]" if extra else ""))
    print(f"Report: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
