#!/usr/bin/env python3
"""
conf_ts_import.py - load test-case IDs and titles from Bluetooth SIG test-suite documents into a LOCAL file.

The SIG publishes each test suite (A2DP.TS, AVDTP.TS, IOPT.TS ...) as a free PDF on bluetooth.com. Their titles are
SIG text, so BluForge does not ship them; the user downloads the PDFs and runs this once per unit:

    python3 conf_ts_import.py A2DP.TS.p22.pdf AVDTP.TS.p22.pdf IOPT.TS.p15.pdf

Every "<ID> [<title>]" entry found (table of contents or body) is written to conformance/ts_import.json next to the
results folder. The conformance runner and report then show the official title next to each test case, add any
A2DP/SNK, AVDTP/SNK and IOPT/A2DP/SNK test cases the built-in catalogue does not list yet (as "not covered"), and
check every 'derived' mapping against its title.

PDF input needs `pdftotext` (poppler-utils). A .txt file (e.g. made with `pdftotext -layout x.pdf x.txt`) works
without it.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import durable                                   # noqa: E402

# ID then a bracketed title; the title may wrap onto the next line in a PDF text dump.
ENTRY_RE = re.compile(r"((?:[A-Z0-9]+/)+B[VI]-\d{2}-[CI])\s*\[([^\]\n]{1,160}(?:\n[^\]\n]{1,160}){0,2})\]")
REV_RE = re.compile(r"Revision:\s*([A-Z0-9]+\.TS\.p\d+)", re.I)
DATE_RE = re.compile(r"Revision Date:\s*(\d{4}-\d{2}-\d{2})", re.I)


def default_path():
    logs = os.environ.get("BLUFORGE_LOGS") or os.path.join(os.path.dirname(HERE), "logs")
    return os.path.join(os.path.dirname(os.path.abspath(logs)), "conformance", "ts_import.json")


def text_of(path):
    if path.lower().endswith(".pdf"):
        if not shutil.which("pdftotext"):
            raise RuntimeError("pdftotext is not installed (dnf install poppler-utils), or pass a .txt export instead")
        r = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, timeout=120)
        if r.returncode != 0:
            raise RuntimeError("pdftotext failed on %s: %s" % (path, r.stderr.decode("utf-8", "replace").strip()))
        return r.stdout.decode("utf-8", "replace")
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def parse(text):
    """Return ({id: title}, {"revision": .., "date": ..}). First occurrence of an ID wins (the table of contents)."""
    out = {}
    for m in ENTRY_RE.finditer(text):
        tid = m.group(1)
        title = re.sub(r"\s+", " ", m.group(2)).strip(" .")
        if tid not in out and title:
            out[tid] = title
    rev = REV_RE.search(text)
    date = DATE_RE.search(text)
    return out, {"revision": rev.group(1) if rev else None, "date": date.group(1) if date else None}


def load(path=None):
    """{id: title} from the local import file, or {} if there is none / it is unreadable."""
    p = path or default_path()
    try:
        with open(p) as f:
            doc = json.load(f)
        t = doc.get("titles", {})
        return t if isinstance(t, dict) else {}
    except (OSError, ValueError):
        return {}


def load_meta(path=None):
    p = path or default_path()
    try:
        with open(p) as f:
            return json.load(f).get("documents", [])
    except (OSError, ValueError):
        return []


def main(argv=None):
    ap = argparse.ArgumentParser(description="Import Bluetooth SIG test-suite IDs/titles for local use")
    ap.add_argument("files", nargs="+", help="test-suite PDFs (or pdftotext .txt exports)")
    ap.add_argument("-o", "--out", default=None, help="output file (default: %s)" % default_path())
    ap.add_argument("--replace", action="store_true", help="start fresh instead of merging into the existing file")
    a = ap.parse_args(argv)
    out_path = a.out or default_path()
    titles = {} if a.replace else load(out_path)
    docs = [] if a.replace else load_meta(out_path)
    for path in a.files:
        try:
            got, meta = parse(text_of(path))
        except (OSError, RuntimeError) as e:
            print("[x] %s: %s" % (path, e))
            return 1
        if not got:
            print("[!] %s: no test-case entries found (is it a Bluetooth test suite?)" % path)
            continue
        titles.update(got)
        docs = [d for d in docs if d.get("file") != os.path.basename(path)]
        docs.append({"file": os.path.basename(path), "revision": meta["revision"], "date": meta["date"],
                     "entries": len(got)})
        print("[+] %s: %d test cases (%s %s)" % (os.path.basename(path), len(got), meta["revision"] or "revision ?",
                                                  meta["date"] or ""))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    doc = {"note": "Local import of Bluetooth SIG test-suite titles. SIG text: not for redistribution.",
           "imported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "documents": docs, "titles": dict(sorted(titles.items()))}
    durable.atomic_write_bytes(out_path, json.dumps(doc, indent=1).encode("utf-8"))
    import conf_catalog
    n_t, n_a = conf_catalog.merge_imported(titles)
    bad = [c for c in conf_catalog.derived_mapping_check() if c["ok"] is False]
    print("[*] %d titles saved to %s; %d match catalogue entries, %d new Sink-side IDs listed as not covered"
          % (len(titles), out_path, n_t, n_a))
    if bad:
        print("[!] %d derived mapping(s) do not match their official title - review them:" % len(bad))
        for c in bad:
            print("    %s expected %s, title: %s" % (c["id"], c["signal"], c["title"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
