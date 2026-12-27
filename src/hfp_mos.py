#!/usr/bin/env python3
"""hfp_mos.py - scores speech files against a reference with ViSQOL in speech mode. Runs in the ViSQOL environment (vq-venv),
called by hfp_voice.py: hfp_mos.py reference.wav degraded.wav [degraded.wav ...] -> {"mos": [...]} on the last line.
One file takes about 10 s of processor time, so files are scored side by side on up to 4 cores."""
import json
import os
import sys

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")               # before numpy loads: one core per file


def one(pair):
    from visqol import VisqolApi
    api = VisqolApi()
    api.create(mode="speech")
    return float(api.measure(*pair).moslqo)


def main(ref, *files):
    import multiprocessing
    with multiprocessing.get_context("spawn").Pool(max(1, min(4, len(files), (os.cpu_count() or 2) - 1))) as pool:
        print(json.dumps({"mos": pool.map(one, [(ref, f) for f in files], chunksize=1)}))


if __name__ == "__main__":
    main(*sys.argv[1:])
