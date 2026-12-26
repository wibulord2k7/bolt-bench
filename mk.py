"""mk.py CASE NSETS SEEDS SECONDS MODE : one marker: plain, legs first (3 leg layouts), the same with tall pieces among the big ones. 2 threads each."""
import json, os, sys, time
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
from concurrent.futures import ProcessPoolExecutor
def job(a):
    case, n, seed, sec, arm, mode = a
    from finals_core import nesting
    from finals_core.nesting import lns
    from finals_core.nesting.bundle_split import balanced_splits
    from finals_core.optimizer import ENGINE, FIRST_SEP_MM, Search
    from finals_core.pipeline import _Run
    from finals_core.schema import load_instance
    inst = load_instance(f"finals_data/{case}.json")
    run = _Run(inst, mode, None, profile="max", seed=0, custom_piece_angles=None, time_budget_s=60, progress=None, options={"workers": 2})
    r = dict(Search(run, 60).proportional(n)); k = None
    if mode == "bundle_one_way":
        o = balanced_splits(r, {s: inst.ratio_area({s: 1}) for s in r}, 4); k = o[seed % len(o)]
    lns.BIG_TALL = float(arm[4:]) if arm.startswith("tall") else 9.0
    q = nesting.NestRequest(ratio=r, mode=mode, time_s=sec, seed=seed, sep_mm=FIRST_SEP_MM, workers=2, bundle_k=k, spyrrow_kwargs=ENGINE); t = time.time()
    try: x = nesting.nest_marker(inst, q) if arm == "plain" else lns.nest_big_first(inst, q, seeds=3, part=0.4, fill_all=arm == "fill", tail=arm == "tail")
    except Exception as e: return dict(case=case, n=n, seed=seed, arm=arm, mode=mode, eta=None, why=repr(e)[:200])
    b = x.meta.get("big_first") or {}
    return dict(case=case, n=n, seed=seed, arm=arm, mode=mode, eta=round(100 * inst.ratio_area(r) / (x.length * inst.W), 4), ok=run.check_marker(r, x.placements)[0],
                free=round(100 * inst.ratio_area(r) / (b["big_length"] * inst.W), 3) if "big_length" in b else None, filled=b.get("filled_length"), filled_all=b.get("filled_all"), length=x.length, tail=b.get("tail"), why=b.get("why"), wall=round(time.time() - t, 1))
if __name__ == "__main__":
    case, n, seeds, sec, mode = sys.argv[1], int(sys.argv[2]), sys.argv[3], float(sys.argv[4]), sys.argv[5]
    jobs = [(case, n, int(s), sec, a, mode) for s in seeds.split(",") for a in os.environ.get("ARMS", "plain,legs,tall0.25").split(",")]
    os.makedirs("out", exist_ok=True)
    with ProcessPoolExecutor(2) as ex, open(f"out/{case}-{n}-{mode}.jsonl", "w") as fh:
        for r in ex.map(job, jobs): fh.write(json.dumps(r) + "\n"); print(r, flush=True)
