"""Read-only iLab Solutions API client for the GRTHub core.

Fetches the service request named by a workbook "Order ID" and pulls the
sample/barcode rows out of its custom forms. Standard library only and no
imports from this repo, so the file can be copied unchanged into
novaseqx_onboard.

Environment:
    ILAB_TOKEN    API bearer token (required)
    ILAB_CORE_ID  core id, default 5672 (Genomics Research and Technology Hub)
    ILAB_API_URL  default https://api.ilabsolutions.com/v1
    ILAB_CLIENT_ID  read by nothing here; the bearer token alone authorizes calls

Facts the parsing relies on (checked against live requests, 2026-12):
- A request's ``name`` equals the workbook Order ID, e.g. ``1126I-22``.
- Grid fields (``type == 'handsontable_grid'``) hold a JSON list of rows with no
  header row; the column titles are the comma-separated ``default`` string.
- Barcode-bearing grids: ``enter_label_here`` (barcode-list forms), ``grid_lib``
  (library table), ``If_Single_Index`` (10x single-index: four i7 oligos).
  Name-only grids: ``grid_samp`` and the spatial ``Sample_Information_*`` grids.
- Customers with many samples attach a spreadsheet instead of filling a grid.
"""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_API_URL = "https://api.ilabsolutions.com/v1"
DEFAULT_CORE_ID = "5672"
_SEQ_RE = re.compile(r"^[ACGTN]{4,32}$")


class ILabError(RuntimeError):
    """Network, auth or response-shape failure talking to iLab."""


# --- HTTP ------------------------------------------------------------------

class ILabClient:
    def __init__(self, token=None, core_id=None, api_url=None, timeout=30, cache_dir=None):
        self.token = token if token is not None else os.environ.get("ILAB_TOKEN", "")
        if not self.token:
            raise ILabError("ILAB_TOKEN is not set")
        self.core_id = str(core_id or os.environ.get("ILAB_CORE_ID") or DEFAULT_CORE_ID)
        self.api_url = (api_url or os.environ.get("ILAB_API_URL") or DEFAULT_API_URL).rstrip("/")
        self.timeout = timeout
        self.cache_dir = cache_dir

    def _get(self, path, params=None):
        url = f"{self.api_url}/cores/{self.core_id}/{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={
            "Authorization": f"bearer {self.token}",
            "Accept": "application/json",
        })
        last = None
        for attempt in range(2):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                return body.get("ilab_response", body)
            except urllib.error.HTTPError as e:
                # Auth and not-found errors will not change on retry.
                if e.code in (401, 403, 404):
                    raise ILabError(f"iLab GET {path} -> HTTP {e.code}") from None
                last = f"HTTP {e.code}"
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                last = type(e).__name__
            if attempt == 0:
                time.sleep(2)
        raise ILabError(f"iLab GET {path} failed: {last}")

    def find_request(self, order_id):
        """The service request whose name is order_id, or None."""
        resp = self._get("service_requests.json", {"name": order_id})
        hits = [r for r in resp.get("service_requests", [])
                if str(r.get("name", "")).strip() == order_id]
        return hits[0] if hits else None

    def custom_forms(self, request_id):
        resp = self._get(f"service_requests/{request_id}/custom_forms.json")
        return resp.get("custom_forms", [])

    def fetch_order(self, order_id):
        """{'request': ..., 'forms': [...]} for order_id, or None if not in iLab.

        Writes the raw responses to cache_dir/<order_id>.json when cache_dir is
        set, so a report can be re-checked later without the API.
        """
        request = self.find_request(order_id)
        if request is None:
            return None
        bundle = {"request": request, "forms": self.custom_forms(request["id"])}
        if self.cache_dir:
            os.makedirs(self.cache_dir, exist_ok=True)
            safe = re.sub(r"[^A-Za-z0-9._-]+", "_", order_id)
            with open(os.path.join(self.cache_dir, f"{safe}.json"), "w") as fh:
                json.dump(bundle, fh, indent=1)
        return bundle


# --- Form parsing -------------------------------------------------------------

def _clean(val):
    if val is None:
        return ""
    s = str(val).strip()
    return "" if s.lower() in ("none", "null", "nan") else s


def _seq(val):
    s = re.sub(r"\s+", "", _clean(val)).upper()
    return s if _SEQ_RE.match(s) else ""


def _role(title):
    """Map a grid column title to name / index_name / i7 / i5 / None."""
    t = title.strip().lower()
    # "index name (i7/i5)" mentions i7 and i5 but holds names, so test it first.
    if t.startswith("index"):
        return "index_name"
    if "i7" in t and ("barcode" in t or "seq" in t):
        return "i7"
    if "i5" in t:
        return "i5"
    if t in ("sample", "sample name", "library name", "sample_name", "sample id"):
        return "name"
    return None


def _grid_rows(field):
    try:
        rows = json.loads(field.get("value") or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    return [r for r in rows if isinstance(r, list) and any(_clean(x) for x in r)]


def parse_grid(field):
    """Rows of one grid field as dicts: name, index_name, i7 (list), i5 (list).

    Column roles come from the field's ``default`` header string. A grid can
    have several i7 columns (10x single-index sets of four oligos) and several
    i5 columns (forward and reverse-complement), so both are lists.
    """
    titles = [t for t in (field.get("default") or "").split(",")]
    roles = [_role(t) for t in titles]
    out = []
    for row in _grid_rows(field):
        rec = {"name": "", "index_name": "", "i7": [], "i5": []}
        for i, val in enumerate(row):
            role = roles[i] if i < len(roles) else None
            if role in ("i7", "i5"):
                s = _seq(val)
                if s:
                    rec[role].append(s)
            elif role and not rec[role]:
                rec[role] = _clean(val)
        if rec["name"] or rec["i7"]:
            out.append(rec)
    return out


BARCODE_GRIDS = ("enter_label_here", "grid_lib", "If_Single_Index")


def form_summary(bundle):
    """Everything the checker needs from one fetched order.

    barcodes: rows from barcode-bearing grids that carry at least one sequence
    samples:  sample names from every grid (barcode and name-only)
    fields:   scalar answers by identifier (num_samp, NovaSeqX_Para, _2, ...)
    """
    barcodes, samples, fields, grids = [], [], {}, []
    for form in bundle.get("forms", []):
        for fld in form.get("fields", []):
            ident = fld.get("identifier") or ""
            if fld.get("type") == "handsontable_grid":
                rows = parse_grid(fld)
                if not rows:
                    continue
                grids.append(f"{form.get('name', '')}:{ident}")
                samples.extend(r["name"] for r in rows if r["name"])
                if ident in BARCODE_GRIDS or any(r["i7"] for r in rows):
                    barcodes.extend(r for r in rows if r["i7"] or r["i5"])
            elif fld.get("type") not in ("text_section", "file"):
                v = _clean(fld.get("value"))
                if v and ident:
                    fields[ident] = v
    req = bundle.get("request", {})
    owner = req.get("owner") or {}
    lab = req.get("lab") or {}
    pis = lab.get("principal_investigators") or []
    return {
        "id": req.get("id"),
        "name": req.get("name"),
        "state": req.get("state"),
        "service_name": req.get("service_name"),
        "owner_email": _clean(owner.get("email")).lower(),
        "lab_name": _clean(lab.get("name")),
        "pi_names": [_clean(p.get("name") if isinstance(p, dict) else p) for p in pis],
        "attachments": [_clean(a.get("fileupload_file_name") or a.get("name"))
                        for a in req.get("attachments") or [] if isinstance(a, dict)],
        "barcodes": barcodes,
        "samples": list(dict.fromkeys(samples)),
        "fields": fields,
        "grids": grids,
    }
