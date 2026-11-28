"""Overlap removal with one point structure for all masters.

Per glyph: contours are grouped by pairs that overlap in every master.  Each
group is merged by the fixed-topology union (union.py) with reference master
400, 45 or 930, whichever replays onto the other masters with XOR area below
the threshold.  Groups that cannot be merged keep their original overlapping
contours (1st-round method for those contours).
Writes PREP/merged2.json."""

import pathops

from common import WEIGHTS
from compat import compat_merge
from measure_helpers import curvature_changes, outside_distance, sarea, self_intersects
from merge_topology import interpolated_outline, split_overlapping, twist_count
from retraces import trim_retraces
from union import build_recipe, deriv, pathops_union, ref_points, replay, segments, to_path

REL_TOL = 5e-4


def area_of(contours):
    p = to_path(contours)
    p.simplify(fix_winding=True)
    return abs(p.area)


def xor_rel(a, b):
    pa, pb = to_path(a), to_path(b)
    pa.simplify(fix_winding=True)
    pb.simplify(fix_winding=True)
    r = pathops.op(pa, pb, pathops.PathOp.XOR)
    return abs(r.area) / max(abs(pa.area), 1)


def inter_area(a, b):
    pa, pb = to_path([a]), to_path([b])
    pa.simplify(fix_winding=True)
    pb.simplify(fix_winding=True)
    return abs(pathops.op(pa, pb, pathops.PathOp.INTERSECTION).area)


def reverses_at_join(contour):
    edges = segments([contour])[0]
    edges = [edge for edge in edges if edge[0] != edge[2] or edge[1] not in (None, edge[0])]
    for before, after in zip(edges, edges[1:] + edges[:1]):
        u, v = deriv(before, 1), deriv(after, 0)
        dot = u[0] * v[0] + u[1] * v[1]
        cross = u[0] * v[1] - u[1] * v[0]
        if dot < 0 and abs(cross) < -dot * 0.001:
            return True
    return False


def try_merge(group_orig, turn_limits=None):
    """group_orig: {w: [contours]} -> ({w: merged contours}, ref, errs) or None"""
    tried = []
    for ref in (400, 45, 930):
        try:
            recipe, ref_out = build_recipe(group_orig[ref])
            rsegs = segments(group_orig[ref])
            res = {}
            errs = {}
            for w in WEIGHTS:
                res[w] = ref_points(ref_out) if w == ref else replay(recipe, ref_out, group_orig[w], rsegs)
                errs[w] = xor_rel(res[w], group_orig[w])
            tried.append((max(errs.values()), ref, res, errs))
            if max(errs.values()) >= REL_TOL:
                continue
            if not sound_union(res, group_orig) or any(reverses_at_join(c) for cs in res.values() for c in cs):
                continue
            if turn_limits and any(curvature_changes(res[w]) > turn_limits[w] for w in WEIGHTS):
                continue
            return res, ref, errs
        except Exception as e:  # noqa
            tried.append((9, ref, None, str(e)))
    return None, None, tried


def match_orientation(source, result):
    biggest_source = max(source[400], key=lambda contour: abs(sarea(contour)))
    biggest_result = max(result[400], key=lambda contour: abs(sarea(contour)))
    if sarea(biggest_source) * sarea(biggest_result) < 0:
        return {w: [list(reversed(c)) for c in result[w]] for w in WEIGHTS}
    return result


def sound_union(outlines, source):
    if any(twist_count(dict(zip(WEIGHTS, contours))) for contours in zip(*(outlines[w] for w in WEIGHTS))):
        return False

    def mid(outline, lo, hi):
        return [interpolated_outline(a, b, 0.5) for a, b in zip(outline[lo], outline[hi])]

    for lo, hi in zip(WEIGHTS, WEIGHTS[1:]):
        original = mid(source, lo, hi)
        merged = mid(outlines, lo, hi)
        if xor_rel(original, merged) == 0:
            continue
        original = ref_points(pathops_union(original))
        merged = ref_points(pathops_union(merged))
        if outside_distance(original, merged) > 3 or outside_distance(merged, original) > 3:
            return False
    return True


def merge_glyph(ch, orig, preserve_turns=False):
    source = orig
    orig = {w: [trim_retraces(c) for c in orig[w]] for w in WEIGHTS}
    n = len(orig[400])
    pair_state = {}
    for i in range(n):
        for j in range(i + 1, n):
            hits = [
                inter_area(orig[w][i], orig[w][j]) > 1.0
                or (preserve_turns and len(pathops_union([orig[w][i], orig[w][j]])) == 1)
                for w in WEIGHTS
            ]
            if any(hits):
                pair_state[(i, j)] = "stable" if all(hits) else "unstable"
    # union-find over stable pairs
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for (i, j), s in pair_state.items():
        if s == "stable":
            parent[find(i)] = find(j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    contours = {w: [] for w in WEIGHTS}
    kept = []  # indices (in output) of contours kept with overlaps
    notes = []
    for g in groups.values():
        if len(g) == 1 and not any(self_intersects(orig[w][g[0]]) for w in WEIGHTS):
            for w in WEIGHTS:
                contours[w].append(orig[w][g[0]])
            # single contour still overlapping something unstable?
            if any(s == "unstable" and g[0] in p for p, s in pair_state.items()):
                kept.append(len(contours[400]) - 1)
            continue
        gorig = {w: [orig[w][i] for i in g] for w in WEIGHTS}
        stable = not any(s == "unstable" and p[0] in g and p[1] in g for p, s in pair_state.items())
        turn_limits = {w: curvature_changes(gorig[w]) for w in WEIGHTS} if preserve_turns else None
        res, ref, info = try_merge(gorig, turn_limits) if stable else (None, None, [])
        if res is None and stable:
            source_twists = any(self_intersects(c) for cs in gorig.values() for c in cs)
            cres, cerr = compat_merge(gorig, WEIGHTS, separate_conflicts=source_twists)
            if cres is not None:
                cx = {w: xor_rel(cres[w], gorig[w]) for w in WEIGHTS}
                if max(cx.values()) < REL_TOL and sound_union(cres, gorig):
                    res, ref, info = cres, "compat", cx
                    notes.append(("compat", g))
                else:
                    notes.append(("compat_failed", g, {w: f"{e:.1e}" for w, e in cx.items()}))
            else:
                notes.append(("compat_failed", g, cerr))
        if res is None:
            notes.append(("group_unmerged", g, [(round(t[0], 5), t[1]) for t in info]))
            for i in g:
                original = {w: orig[w][i] for w in WEIGHTS}
                parts = [original]
                if twist_count(original):
                    independent, _, _ = try_merge({w: [c] for w, c in original.items()})
                    if independent:
                        independent = match_orientation({w: [c] for w, c in original.items()}, independent)
                        parts = [dict(zip(WEIGHTS, cs)) for cs in zip(*(independent[w] for w in WEIGHTS))]
                    else:
                        parts = split_overlapping(original) or parts
                for part in parts:
                    for w in WEIGHTS:
                        contours[w].append(part[w])
                    kept.append(len(contours[400]) - 1)
            continue
        if ref not in (400, "compat"):
            notes.append(("ref", ref))
        oriented = match_orientation(gorig, res)
        if oriented is not res:
            res = oriented
            notes.append(("reversed",))
        unstable_touch = any(s == "unstable" and (p[0] in g) != (p[1] in g) for p, s in pair_state.items())
        for c400, c45, c930 in zip(res[400], res[45], res[930]):
            contours[400].append(c400)
            contours[45].append(c45)
            contours[930].append(c930)
            if unstable_touch:
                kept.append(len(contours[400]) - 1)
        notes.append(("xor", {w: f"{e:.1e}" for w, e in info.items()}))
    if preserve_turns and not kept:
        limits = {w: curvature_changes(source[w]) for w in WEIGHTS}
        if any(curvature_changes(contours[w]) > limits[w] for w in WEIGHTS):
            exact, _ = compat_merge(source, WEIGHTS)
            if exact and sound_union(exact, source) and all(xor_rel(source[w], exact[w]) < REL_TOL and
                             curvature_changes(exact[w]) <= limits[w] for w in WEIGHTS):
                contours = match_orientation(source, exact)
                kept = []
                notes.append(("whole_outline",))
    # final check vs original fill
    final_err = {w: xor_rel(contours[w], source[w]) for w in WEIGHTS}
    res_out = dict(ch=ch, contours=contours, kept=sorted(set(kept)),
                   unstable=[list(p) for p, s in pair_state.items() if s == "unstable"],
                   final_err=final_err, notes=notes)
    status = "full" if not kept else "partial"
    return res_out, status
