"""Virtual Clipboard: the 'Illumina' tab where staff log each order at intake.

The sheet is private, so it is read through the run planner's Apps Script web app
(novaseqx_onboard gas/planner/src/web.js), which returns the tab as JSON to a POST
carrying a shared token:

    CLIPBOARD_URL=https://script.google.com/macros/s/<deployment id>/exec
    CLIPBOARD_TOKEN=<value of the CLIPBOARD_EXPORT_TOKEN script property>

load() also reads a saved copy: the JSON this module caches, or an xlsx/csv
download of the tab. check_order() compares one order of a run with its intake
rows. No imports from this repo, so the file can be copied unchanged into
bcl_conversion and novaseqx_onboard.
"""
import csv
import datetime
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

TAB = "Illumina"
ERROR, WARN, INFO = "error", "warn", "info"
_ORDER_RE = re.compile(r"(?<![0-9A-Za-z])(\d{4}I-\d{1,3})(?!\d)")  # "1226I-09_AthaK" too
_XPLUS_RE = re.compile(r"novaseq\s*x|x\s*plus", re.I)


class ClipboardError(Exception):
    pass


# --- Reading --------------------------------------------------------------------

def _cell(v):
    if v is None:
        return ""
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def fetch(url=None, token=None, timeout=90):
    """The tab as a list of rows of strings, from the web app. Raises ClipboardError."""
    url = url or os.environ.get("CLIPBOARD_URL", "")
    token = token or os.environ.get("CLIPBOARD_TOKEN", "")
    if not url or not token:
        raise ClipboardError("CLIPBOARD_URL and CLIPBOARD_TOKEN not set")
    # POST keeps the token out of URLs and logs. Apps Script answers with a 302 to
    # script.googleusercontent.com, which urllib follows as a GET.
    data = urllib.parse.urlencode({"token": token}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ClipboardError(f"cannot reach the clipboard web app: {e}") from e
    try:
        payload = json.loads(body)
    except ValueError:
        # A Google login or error page: the deployment is not open to anonymous callers.
        raise ClipboardError("clipboard web app did not return JSON (deployment access must be 'Anyone')")
    if not payload.get("ok"):
        raise ClipboardError(f"clipboard web app: {payload.get('error', 'unknown error')}")
    return [[_cell(c) for c in r] for r in payload.get("rows", [])]


def save(rows, path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as fh:
        json.dump({"ok": True, "tab": TAB, "rows": rows}, fh)


def load(path):
    """Rows from a cached .json, a .csv download, or an .xlsx (its 'Illumina' tab)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".json":
        with open(path) as fh:
            return [[_cell(c) for c in r] for r in json.load(fh).get("rows", [])]
    if ext == ".csv":
        with open(path, newline="", encoding="utf-8-sig") as fh:
            return [[_cell(c) for c in r] for r in csv.reader(fh)]
    if ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb[TAB] if TAB in wb.sheetnames else wb.worksheets[0]
        rows = [[_cell(c) for c in r] for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    raise ClipboardError(f"unsupported clipboard file: {path}")


def _date(text):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return text[:10]
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", text)
    if m:
        y = int(m.group(3))
        y += 2000 if y < 100 else 0
        return f"{y:04d}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return text


def parse(rows):
    """Intake rows, newest first as on the tab. Header: the first row (of 30) with
    'Date Received' and 'Order ID'. -> [{row, date, lab, user, orders, samples,
    samples_text, sequencer, xplus, reads}]"""
    h = next((i for i, r in enumerate(rows[:30]) if "Date Received" in r and "Order ID" in r), None)
    if h is None:
        raise ClipboardError("no header row with 'Date Received' and 'Order ID'")
    hdr = [re.sub(r"[.?]", "", c).strip().lower() for c in rows[h]]

    def col(name):
        return hdr.index(name) if name in hdr else None

    c = {k: col(n) for k, n in {"date": "date received", "lab": "lab id", "user": "user name",
                                 "order": "order id", "samples": "# of samples", "sequencer": "sequencer",
                                 "reads": "# of reads (m)"}.items()}
    out = []
    for i, r in enumerate(rows[h + 1:], start=h + 2):
        g = {k: (r[j] if j is not None and j < len(r) else "") for k, j in c.items()}
        orders = _ORDER_RE.findall(g["order"])
        if not orders:
            continue
        lab = g["lab"] or re.sub(r"^\d{4}I-\d{1,3}[\s_]*", "", g["order"]).split(" ")[0]
        n = re.sub(r"[,\s]", "", g["samples"])
        # '20+10': two pools logged on one row.
        total = sum(int(x) for x in n.split("+")) if re.fullmatch(r"\d+(\+\d+)*", n) else None
        out.append({"row": i, "date": _date(g["date"]), "lab": lab.strip(), "user": g["user"],
                    "orders": orders, "samples": total, "samples_text": g["samples"],
                    "sequencer": g["sequencer"], "xplus": bool(_XPLUS_RE.search(g["sequencer"])),
                    "reads": g["reads"]})
    return out


def index(intakes):
    """{order id: [intake, ...]}"""
    by = {}
    for it in intakes:
        for o in it["orders"]:
            by.setdefault(o, []).append(it)
    return by


# --- Comparison -----------------------------------------------------------------

def _finding(sev, order, check, msg, workbook="", clip=""):
    # Same keys as ilab_check's findings; the "ilab" column holds the clipboard value.
    return {"severity": sev, "order": order, "sample": "", "check": check,
            "workbook": workbook, "ilab": clip, "message": msg}


def _lab_key(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def check_order(order, summary_rows, wb_rows, by_order):
    """Findings for one order. by_order is index(parse(rows))."""
    hits = by_order.get(order, [])
    if not hits:
        return [_finding(WARN, order, "clipboard",
                         f"Order not on the Virtual Clipboard '{TAB}' tab; not logged at intake?")]
    where = ", ".join(f"row {h['row']} ({h['date']})" for h in hits)
    out = []
    labs = list(dict.fromkeys(s["lab"] for s in summary_rows if s.get("lab")))
    clip_labs = {_lab_key(h["lab"]) for h in hits if h["lab"]}
    for lab in labs:
        if clip_labs and _lab_key(lab) not in clip_labs:
            out.append(_finding(WARN, order, "clipboard lab", f"Lab ID differs from the clipboard ({where})",
                                lab, " / ".join(dict.fromkeys(h["lab"] for h in hits))))
    if not any(h["xplus"] for h in hits):
        out.append(_finding(WARN, order, "clipboard sequencer",
                            f"Clipboard intake is not for the NovaSeq X Plus ({where})", "",
                            " / ".join(dict.fromkeys(h["sequencer"] for h in hits)) or "(blank)"))
    names = {r["name"] for r in wb_rows if r.get("name")}
    counts = [h["samples"] for h in hits if h["samples"] is not None]
    if names and counts and len(names) not in counts and len(names) != sum(counts):
        # Staff count libraries or pools on the clipboard, not always samples.
        out.append(_finding(INFO, order, "clipboard count",
                            f"Sample count differs from the clipboard '# of Samples' ({where})",
                            str(len(names)), " / ".join(h["samples_text"] for h in hits)))
    reads = " / ".join(h["reads"] for h in hits if h["reads"])
    out.append(_finding(INFO, order, "clipboard",
                        f"On the clipboard: {where}" + (f", {reads} M reads" if reads else "")))
    return out
