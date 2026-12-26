"""Big pieces first: nest the large pieces alone, drop the small ones into the holes, let the engine finish.

In a one_way marker of trousers the legs alone already need 92 to 96 % of the length, so the arrangement of the legs
decides the result. Nested together with a hundred small pieces the engine finds that arrangement slowly; alone it
needs a few seconds.

    big pieces only (engine) -> small ones, largest first, into the first hole that takes them (or behind the marker)
    -> engine on everything, starting from that layout

`nest_big_first` takes and returns the same objects as `spyrrow_engine.nest_marker`, and its result can be continued
with `NestRequest.continue_from`. Measurements: docs/lab/lns.md.
"""
from __future__ import annotations

from dataclasses import replace
import time

from shapely.geometry import Polygon

from ..schema import Instance, Placement, make_placement
from . import bundle_split
from .fallback import BLPacker, get_shape
from .spyrrow_engine import NestError, NestRequest, NestResult, _clean_ratio, build_specs, nest_marker

BIG_SHARE = 0.3            # "big" = at least this share of the largest piece's area
BIG_TALL = 9.0             # pieces at least this part of the fabric width tall count as big too (waistbands: 0.25)
SKELETON_TIME = 0.25       # share of the time for the big pieces alone
FILL_TIME = 0.15           # at most this share for placing the small ones
START_SEP_MM = 0.012       # engine clearance afterwards: less than the layout has, so the engine accepts it
FILL_SEP_MM = 0.08         # wide, because the engine widens sharp corners by more than its clearance
TAIL_SHARE = 0.12          # small pieces that the filling puts in this last part of the marker found no hole
EDGE_MM = 0.04             # the engine wants half its clearance at the fabric edges too


def split_big(instance: Instance, ratio: dict[str, int], share: float = BIG_SHARE) -> set[tuple[str, str]]:
    """(size, piece id) of the big pieces of a marker."""
    pieces = [p for s in ratio for p in instance.pieces_of(s)]
    limit = share * max(p.area for p in pieces)
    return {(p.size, p.id) for p in pieces if p.area >= limit or p.bbox[3] - p.bbox[1] >= BIG_TALL * instance.W}


def _fill(instance: Instance, req: NestRequest, ratio: dict[str, int], big: set[tuple[str, str]],
          skeleton: list[Placement], deadline: float) -> list[Placement]:
    """The skeleton plus every small piece at the leftmost free place, largest first."""
    custom = req.custom_piece_angles if req.mode == "free_180" else None
    packer = BLPacker(instance.W - 2 * EDGE_MM, FILL_SEP_MM, deadline=deadline)
    for p in skeleton:
        packer.add(Polygon([(x, y - EDGE_MM) for x, y in p.vertices]))
    out = list(skeleton)
    specs = [s for s in build_specs(instance, ratio, req.mode, custom, req.bundle_k) if (s.size, s.piece_id) not in big]
    for s in sorted(specs, key=lambda s: -instance.piece(s.size, s.piece_id).area):
        piece = instance.piece(s.size, s.piece_id)
        for _ in range(s.demand):
            shape, x, y = packer.place([get_shape(piece, a) for a in s.angles])
            tx, ty = shape.tx_ty(x, y)
            out.append(make_placement(piece, shape.angle, tx, ty + EDGE_MM, marker_id=0, set_id=s.sets[0]))
    return out


def tail_pieces(start: list[Placement], big: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """(size, piece id) of the small pieces with a copy centred in the last TAIL_SHARE of a filled layout."""
    end = max(x for p in start for x, _ in p.vertices)
    out = set()
    for p in start:
        xs = [x for x, _ in p.vertices]
        if (p.size, p.piece_id) not in big and (min(xs) + max(xs)) / 2 > (1.0 - TAIL_SHARE) * end:
            out.add((p.size, p.piece_id))
    return out


def long_share(instance: Instance) -> float:
    """Part of the order's pattern area in pieces longer than 0.6 of the fabric width (trouser legs: 0.8 to 0.9)."""
    area = {p: p.area * p.quantity * instance.order.get(p.size, 0) for p in instance.pieces}
    far = [p for p in instance.pieces if max(p.bbox[2] - p.bbox[0], p.bbox[3] - p.bbox[1]) >= 0.6 * instance.W]
    return sum(area[p] for p in far) / sum(area.values())


def nest_big_first(instance: Instance, req: NestRequest, big_share: float = BIG_SHARE, seeds: int = 1,
                   part: float = SKELETON_TIME, fill_all: bool = False, tail: bool = False) -> NestResult:
    """Nest one marker, big pieces first, within req.time_s. The result passes the strict checker (as `nest_marker`).

    `seeds` > 1: that many layouts of the big pieces share their part of the time, the shortest is filled. Big pieces
    decide the length and their layouts differ by 1 to 4 % between seeds.

    `fill_all`: fill every one of those layouts and go on from the shortest filled one.

    `tail`: nest the big pieces once more, together with the small ones the filling had to put at the end, fill that
    layout too and go on from it when it is shorter. Takes one more layout's time from the last engine step.

    Falls back to a plain `nest_marker` in the time left when there is nothing to split or a step fails.
    result.meta["big_first"] = {"big_length", "filled_length"} tells how far the big pieces alone reach, or {"why"}."""
    t0 = time.perf_counter()
    ratio = _clean_ratio(instance, req.ratio)
    if req.mode == "bundle_one_way":
        req = replace(req, bundle_k=bundle_split.normalize_k(ratio, req.bundle_k))
    big = split_big(instance, ratio, big_share)
    info: dict[str, object] = {}

    def left() -> float:
        return req.time_s - (time.perf_counter() - t0)

    try:
        if all((p.size, p.id) in big for s in ratio for p in instance.pieces_of(s)) or req.time_s < 6:
            raise NestError("nothing to split")
        each = max(2.0, part * req.time_s / seeds)

        def nest_only(chosen: set[tuple[str, str]], i: int) -> NestResult:
            only = replace(instance, pieces=tuple(p for p in instance.pieces if (p.size, p.id) in chosen))
            some = {s: c for s, c in ratio.items() if only.pieces_of(s)}
            k = {s: v for s, v in req.bundle_k.items() if s in some} if req.bundle_k is not None else None
            return nest_marker(only, replace(req, ratio=some, bundle_k=k, time_s=each, seed=req.seed + 7919 * i,
                                             max_len=None, continue_from=None, warm_start=None))

        skeletons = sorted((nest_only(big, i) for i in range(seeds)), key=lambda r: r.length)
        skeletons = skeletons if fill_all else skeletons[:1]
        end = time.perf_counter() + FILL_TIME * req.time_s
        filled = []
        for i, sk in enumerate(skeletons):
            if i and time.perf_counter() > end:
                break
            start = _fill(instance, req, ratio, big, sk.placements, end)
            filled.append((max(x for p in start for x, _ in p.vertices), i, sk.length, start))
        info["filled_length"], info["filled_from"], info["big_length"], start = min(filled, key=lambda f: f[:2])
        info["filled_all"] = [round(f[0], 1) for f in filled]
        more = tail_pieces(start, big) if tail else set()
        if more and left() > 2 * each:
            sk = nest_only(big | more, seeds)
            again = _fill(instance, req, ratio, big | more, sk.placements, time.perf_counter() + FILL_TIME * req.time_s)
            length = max(x for p in again for x, _ in p.vertices)
            info["tail"] = {"pieces": sorted(f"{s}:{i}" for s, i in more), "big_length": sk.length, "filled_length": length,
                            "used": length < info["filled_length"]}
            if length < info["filled_length"]:
                info["filled_length"], info["big_length"], start = length, sk.length, again
        info["fill_done_s"] = round(time.perf_counter() - t0, 2)
        out = nest_marker(instance, replace(
            req, time_s=max(2.0, left()), sep_mm=START_SEP_MM, warm_start=start, continue_from=None,
            spyrrow_kwargs={**(req.spyrrow_kwargs or {}), "poly_simpl_tolerance": None}))
        if out.meta.get("warm_start") != "used":          # the old engine build cannot start from placements
            info["why"] = str(out.meta.get("warm_start"))
        elif out.meta["attempts"] > 1:
            info["why"] = "the engine refused the start layout"
    except NestError as exc:
        info["why"] = str(exc)[:200]
        out = nest_marker(instance, replace(req, time_s=max(1.0, left())))
    out.meta["big_first"] = info
    out.time_s = time.perf_counter() - t0
    return out
