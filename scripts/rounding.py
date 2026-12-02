"""Round compatible TrueType outlines and report the emitted corner geometry."""
import math
import statistics as st

from common import ALLO_CORNER_RATIO, ALLO_END_RATIO
from geom import unit, winding
from round_geometry import (
    Contour,
    arc_inside,
    corner_arc,
    cut_samples,
    emit_contour,
    corner_slots,
    others_winding,
    param_at_chord,
    prepare_rounding,
    qder,
    qev,
    seg_len,
    thickness,
)
from stroke_ends import cap_contacts, contact, is_stroke_end, split_cap, stroke_end_measurement
from measure_helpers import end_angle
from round_safety import midpoint_contour
HEAVY = 930

def round_glyph(masters, cfg, *, prepared=None, round_weights=None):
    W = sorted(masters)
    corner_only_weights = cfg.get("corner_only_weights", W)
    corner_factors = cfg.get("corner_factors", {})
    extent_bias = cfg.get("extent_bias", {})
    open_ends = cfg.get("open_ends", ())
    corner_regions = cfg.get("corner_regions", {})
    overlap = cfg.get("keep_overlaps")
    visible_corners = cfg.get("visible_corners", {})
    union_corners = cfg.get("union_corners", {})
    ex, A, original_paths = prepared if prepared is not None else prepare_rounding(masters, cfg)
    n_on = [[sum(1 for p in c if p[2]) for c in ex[w]] for w in W]
    assert all(x == n_on[0] for x in n_on), "structure mismatch"
    cand = {w: [[(r is not None and r["ang"] >= cfg["min_angle"] and r["ang"] < cfg.get("max_angle", 181) and (r["convex"] or r["own_convex"]))
                 for r in A[w][0][ci]] for ci in range(len(ex[w]))] for w in W}
    covered_stops = {w: set() for w in W}
    for w, visible in visible_corners.items():
        for ci, rows in enumerate(A[w][0]):
            for k, r in enumerate(rows):
                if cand[w][ci][k] and not visible(r):
                    cand[w][ci][k] = False
                    if not cfg.get("shallow_caps"):
                        covered_stops[w].add((ci, k))
    active = {w: [[False] * n_on[0][ci] for ci in range(len(ex[w]))] for w in W}
    corner = []
    for ci in range(len(ex[W[0]])):
        cnt = [sum(cand[w][ci][k] for w in W) for k in range(n_on[0][ci])]
        for w in W:
            runs = {}
            for k, r in enumerate(A[w][0][ci]):
                if r is not None and cand[w][ci][k]:
                    runs.setdefault(r["run"], []).append(k)
            for rid, ks in runs.items():
                best = max(ks, key=lambda k: (cnt[k], k))
                active[w][ci][best] = True
        corner.append([any(active[w][ci][k] for w in W) for k in range(n_on[0][ci])])
    if cfg["mode"] == "v6":
        med = {}
        for w in W:
            ts = []
            for rows in A[w][0]:
                for r in rows:
                    if r and "t_in" in r:
                        for t in (r["t_in"], r["t_out"]):
                            if t:
                                ts.append(t)
            med[w] = st.median(ts)
    out = {}
    records = []
    slots = corner_slots(ex[W[0]], corner)
    for w in W if round_weights is None else round_weights:
        corner_only = cfg.get("corner_only", ()) if w in corner_only_weights else ()
        radius_factors = cfg.get("radius_factors", {}) if w in cfg.get("radius_weights", W) else {}
        regular_overlap = overlap and w == 400 and not cfg.get("shallow_caps")
        info, polys, cpolys = A[w]
        original_path = original_paths[w]
        capped_contours = set()
        for rond in sorted(cfg["ronds"], key=lambda r: (r not in (0, 100), r)):
            scale = 0 if rond == 0 else (1.0 if rond == 100 else cfg["r50"] if rond == 50 else rond / 100)
            want = {}
            for ci, rows in enumerate(info):
                for k, r in enumerate(rows):
                    if not corner[ci][k] or r is None or not active[w][ci][k]:
                        continue
                    if r["ang"] < 1:
                        want[(ci, k)] = dict(e=0.0, kind="flat", t=None, rt=0.0)
                        continue
                    ts = [t for t in (r.get("t_in"), r.get("t_out")) if t]
                    t = min(ts) if ts else None
                    tan_half = math.tan(math.radians(min(r["ang"], 170)) / 2)
                    if cfg["mode"] == "v6":
                        rt = med[w] / 2 * cfg["v6_coef"]
                        kind = "v6"
                    else:
                        kind = "corner"
                        rt = ALLO_CORNER_RATIO[w] * t if t else 0.0
                    want[(ci, k)] = dict(e=rt * tan_half * scale, kind=kind, t=t, rt=rt * scale, tan_half=tan_half)
            paths = {}
            for ci, rows in enumerate(info):
                m = len(rows)
                C = Contour(ex[w][ci])
                segs = [C.seg_after(k) for k in range(m)]
                lens = [seg_len(s) if s[1] is not None else math.dist(s[0], s[2]) for s in segs]
                active_runs = {rows[j]["run"] for j in range(m) if rows[j] is not None and active[w][ci][j]}

                def is_stop(k):
                    r = rows[k]
                    if corner[ci][k] and active[w][ci][k]:
                        return True
                    if r is None or r["run"] in active_runs:
                        return False
                    return r["ang"] >= cfg["min_angle"]
                maxseg = cfg.get("max_walk", 8)
                for k in range(m):
                    if (ci, k) not in want:
                        continue
                    pin, L, j = [], 0.0, k
                    for _ in range(maxseg):
                        j = (j - 1) % m
                        pin.append(j)
                        L += lens[j]
                        if is_stop(j) or j == k:
                            break
                    in_stop = j
                    Lin = L
                    pout, L, j = [], 0.0, k
                    for _ in range(maxseg):
                        pout.append(j)
                        L += lens[j]
                        j = (j + 1) % m
                        if is_stop(j) or j == k:
                            break
                    out_stop = j
                    paths[(ci, k)] = dict(pin=pin, Lin=Lin, in_stop=in_stop, pout=pout, Lout=L, out_stop=out_stop,
                                          segs=segs, lens=lens)
            if cfg["mode"] != "v6":
                stops = want.keys() | covered_stops[w]
                for key, d in want.items():
                    if d["kind"] == "flat" or not d["t"]:
                        continue
                    ci, k = key
                    P = paths[key]
                    kind = "corner"
                    if (ci, P["in_stop"]) in stops and P["Lin"] <= 1.3 * d["t"]:
                        kind = "end"
                    if (ci, P["out_stop"]) in stops and P["Lout"] <= 1.3 * d["t"]:
                        kind = "end"
                    ratio = ALLO_END_RATIO if kind == "end" else ALLO_CORNER_RATIO[w]
                    d["kind"] = kind
                    tt = d["t"]
                    if kind == "end" and cfg.get("end_edge_t"):
                        ends_L = [P["Lin"]] if (ci, P["in_stop"]) in stops and P["Lin"] <= 1.3 * d["t"] else []
                        ends_L += [P["Lout"]] if (ci, P["out_stop"]) in stops and P["Lout"] <= 1.3 * d["t"] else []
                        tt = min([d["t"]] + ends_L)
                    d["rt"] = ratio * tt * scale
                    d["e"] = d["rt"] * d["tan_half"]
                    row = info[ci][k]
                    if row["convex"] and 120 < row["ang"] < 179:
                        legs = (P["pin"], P["pout"])
                        width = [
                            thickness(P["segs"][j], polys)
                            for leg in legs
                            for j in [next((j for j in leg if P["lens"][j] > 2 * tt), leg[-1])]
                        ]
                        if all(width):
                            target = ALLO_CORNER_RATIO[w] * min(width) * d["tan_half"] * scale
                            d["e"] = max(d["e"], target)
            for (ci, k), target in want.items():
                target["e"] *= radius_factors.get(ci, 1) * corner_factors.get((w, ci, k), corner_factors.get((w, ci, None), 1))
            source_rows = {key: dict(info[key[0]][key[1]], t=d["t"], Lout=paths[key]["Lout"],
                                     next_k=paths[key]["out_stop"]) for key, d in want.items()}
            ends, moved = stroke_end_measurement(source_rows)
            end_contacts = {(key, "in") for key in ends} | {
                ((ci, source_rows[ci, k]["next_k"]), "out") for ci, k in ends
            } if cfg.get("shallow_caps") else set()

            def junction_geom(key, e, side):
                if key[0] in corner_only or (key, side) in end_contacts or not cfg.get("junction"):
                    return None
                ci, k = key
                P = paths[key]
                rows = info[ci]
                m = len(rows)
                stop = P["in_stop"] if side == "in" else P["out_stop"]
                L = P["Lin"] if side == "in" else P["Lout"]
                if e <= 0.95 * L:
                    return None
                rs = rows[stop]
                if rs is None or corner[ci][stop] or rs["convex"] or rs["ang"] < cfg["min_angle"]:
                    return None
                segs = P["segs"]
                if side == "out":
                    sb = segs[stop]
                    if sb[1] is not None:
                        return None
                    J, far = sb[0], sb[2]
                else:
                    sb = segs[(stop - 1) % m]
                    if sb[1] is not None:
                        return None
                    J, far = sb[2], sb[0]
                dJ = unit(far[0] - J[0], far[1] - J[1])
                r = rows[k]
                v = r["v"]
                d1, d2 = r["d1"], r["d2"]
                A_in = (v[0] - d1[0] * e, v[1] - d1[1] * e)
                A_out = (v[0] + d2[0] * e, v[1] + d2[1] * e)
                n1 = (-d1[1], d1[0])
                n2 = (-d2[1], d2[0])
                den = n1[0] * n2[1] - n1[1] * n2[0]
                if abs(den) < 1e-6:
                    return None
                t1 = ((A_out[0] - A_in[0]) * n2[1] - (A_out[1] - A_in[1]) * n2[0]) / den
                Cc = (A_in[0] + n1[0] * t1, A_in[1] + n1[1] * t1)
                rad = math.dist(Cc, A_in)
                fx, fy = J[0] - Cc[0], J[1] - Cc[1]
                b_ = fx * dJ[0] + fy * dJ[1]
                c_ = fx * fx + fy * fy - rad * rad
                disc = b_ * b_ - c_
                if disc < 0:
                    return None
                target = A_in if side == "in" else A_out
                sols = [-b_ - math.sqrt(disc), -b_ + math.sqrt(disc)]
                sol = min(sols, key=lambda s_: math.dist((J[0] + dJ[0] * s_, J[1] + dJ[1] * s_), target))
                lenJ = math.dist(J, far)
                if sol > 0.9 * lenJ or sol < -e:
                    return None
                Pp = (J[0] + dJ[0] * sol, J[1] + dJ[1] * sol)
                cr = lambda a, b: a[0] * b[1] - a[1] * b[0]
                va = (A_in[0] - Cc[0], A_in[1] - Cc[1])
                vb = (A_out[0] - Cc[0], A_out[1] - Cc[1])
                vp = (Pp[0] - Cc[0], Pp[1] - Cc[1])
                if not (cr(va, vp) * cr(va, vb) >= 0 and cr(vp, vb) * cr(va, vb) >= 0):
                    return None
                tng = (-vp[1], vp[0]) if cr(va, vb) > 0 else (vp[1], -vp[0])
                tng = unit(*tng)
                seq = P["pin"] if side == "in" else P["pout"]
                cons_v = [j if side == "in" else (j + 1) % m for j in seq]
                return dict(P=Pp, d=tng, cons_v=cons_v, cons_s=list(seq))

            lim = {key: dict(e_in=d["e"], e_out=d["e"]) for key, d in want.items()}
            for key, d in want.items():
                ci, k = key
                P = paths[key]
                b = (ci, P["out_stop"])
                L = P["Lout"]
                ea = d["e"]
                if b in want and b != key:
                    eb = want[b]["e"]
                    if ea + eb > 0.98 * L:
                        if cfg.get("share") == "prop2" and min(ea, eb) <= 0.49 * L:
                            if ea <= eb:
                                eb = 0.98 * L - ea
                            else:
                                ea = 0.98 * L - eb
                        elif cfg.get("share") in ("prop", "prop2"):
                            sc = 0.98 * L / (ea + eb)
                            ea, eb = ea * sc, eb * sc
                        elif min(ea, eb) <= 0.49 * L:
                            if ea <= eb:
                                eb = 0.98 * L - ea
                            else:
                                ea = 0.98 * L - eb
                        else:
                            ea = eb = 0.49 * L
                    lim[key]["e_out"] = min(lim[key]["e_out"], ea)
                    lim[b]["e_in"] = min(lim[b]["e_in"], eb)
                else:
                    if junction_geom(key, d["e"], "out") is None:
                        lim[key]["e_out"] = min(lim[key]["e_out"], 0.95 * L)
                a = (ci, P["in_stop"])
                if not (a in want and a != key):
                    if junction_geom(key, d["e"], "in") is None:
                        lim[key]["e_in"] = min(lim[key]["e_in"], 0.95 * P["Lin"])
            def walk(key, e, side):
                P = paths[key]
                segs, lens = P["segs"], P["lens"]
                rem = e
                consumed_v, consumed_s = [], []
                seq = P["pin"] if side == "in" else P["pout"]
                for idx, j in enumerate(seq):
                    s = segs[j]
                    last = idx == len(seq) - 1
                    if rem <= lens[j] + 1e-9 or last:
                        rem = min(rem, lens[j])
                        if s[1] is None:
                            L = max(lens[j], 1e-9)
                            u = 1 - rem / L if side == "in" else rem / L
                            A = (s[0][0] + (s[2][0] - s[0][0]) * u, s[0][1] + (s[2][1] - s[0][1]) * u)
                            dvec = unit(s[2][0] - s[0][0], s[2][1] - s[0][1])
                        else:
                            u = param_at_chord(*s, rem, side == "in")
                            A = qev(*s, u)
                            dvec = unit(*qder(*s, u))
                            if dvec == (0.0, 0.0):
                                dvec = unit(s[2][0] - s[0][0], s[2][1] - s[0][1])
                        return A, dvec, (j, u), consumed_v, consumed_s
                    rem -= lens[j]
                    consumed_s.append(j)
                    consumed_v.append(j if side == "in" else (j + 1) % len(segs))
                raise RuntimeError("walk")

            def make_arc(key, e, square):
                r = info[key[0]][key[1]]
                back, front = extent_bias.get((w, *key), (1.0, 1.0))
                jg_in = junction_geom(key, e, "in") if back == front == 1 else None
                jg_out = junction_geom(key, e, "out") if back == front == 1 else None
                if jg_in:
                    A_in, d1, land_in, cv_in, cs_in = jg_in["P"], jg_in["d"], None, jg_in["cons_v"], jg_in["cons_s"]
                else:
                    A_in, d1, land_in, cv_in, cs_in = walk(key, e * back, "in")
                if jg_out:
                    A_out, d2, land_out, cv_out, cs_out = jg_out["P"], jg_out["d"], None, jg_out["cons_v"], jg_out["cons_s"]
                else:
                    A_out, d2, land_out, cv_out, cs_out = walk(key, e * front, "out")
                points = corner_arc((A_in, d1), (A_out, d2), r["v"], e, square)
                return dict(pts=points, land_in=land_in, land_out=land_out,
                            cv_in=cv_in, cs_in=cs_in, cv_out=cv_out, cs_out=cs_out, d1=d1, d2=d2)
            arcs = {}
            notes = {}
            for key, d in want.items():
                ci, k = key
                r = info[ci][k]
                e = min(lim[key]["e_in"], lim[key]["e_out"])
                note, accepted = "", None
                sq = d["kind"] == "corner" and cfg.get("square", True)
                if cfg["mode"] == "v6" and e > 0:
                    v = r["v"]
                    near = others_winding(cpolys, ci, *v) != 0
                    if not near:
                        for j, p in enumerate(cpolys):
                            if j == ci:
                                continue
                            for poly in p:
                                for q in poly:
                                    if math.dist(q, v) < 12:
                                        near = True
                                        break
                    if near:
                        e = 0.0
                        note = "skipped"
                if cfg["mode"] != "v6" and e > 0:
                    bis = unit(-r["d1"][0] + r["d2"][0], -r["d1"][1] + r["d2"][1])
                    outside = (r["v"][0] - 2 * bis[0], r["v"][1] - 2 * bis[1])
                    wq = winding(cpolys[ci], *outside)
                    ok_e = None
                    for fr in ((1.0, 0.9, 0.8) if w == HEAVY or regular_overlap else (1.0,)) + (0.7, 0.5, 0.35, 0.25, 0.15):
                        arc = make_arc(key, e * fr, sq)
                        if not arc_inside(arc, original_path, polys):
                            arc = make_arc(key, e * fr, False) if sq and w == HEAVY else None
                            if arc is None or not arc_inside(arc, original_path, polys):
                                continue
                        samples = cut_samples(r, arc["pts"])
                        if ci in corner_only and not all(corner_regions[w](p) for p in samples):
                            continue
                        states = []
                        for p in samples:
                            wo = others_winding(cpolys, ci, *p)
                            wa = winding(cpolys[ci], *p)
                            states.append(((wo + wa) != 0, (wo + wq) != 0))
                        removed = sum(bf and not af for bf, af in states)
                        if overlap:
                            owner = w in union_corners and union_corners[w](r)
                            okv = r["convex"] and (owner or removed >= (1 if regular_overlap else 3)) and not any(af and not bf for bf, af in states)
                        elif cfg.get("vis_inside_only"):
                            okv = removed >= 3 and not any(bf and af for bf, af in states)
                        else:
                            okv = removed == len(states)
                        if okv:
                            ok_e, accepted = e * fr, arc
                            note = "" if fr == 1.0 else f"shrunk{fr}"
                            break
                        if fr == 1.0 and all(bf == af for bf, af in states):
                            ok_e = 0.0
                            note = "hidden"
                            break
                    if ok_e is None:
                        ok_e = 0.0
                        note = "partly_covered"
                    e = ok_e
                arcs[key] = (accepted or (make_arc(key, e, sq) if e > 0 else None), e)
                notes[key] = note

            caps, cap_radii = {}, {}
            skewed = set()
            if rond == 100:
                for key, first in want.items():
                    ci, k = key
                    path = paths[key]
                    partner = (ci, path["out_stop"])
                    if ((w, *key) in open_ends or not corner_factors.get((w, *key), 1)
                            or not corner_factors.get((w, *partner), 1)
                            or (w, *key) in extent_bias or (w, *partner) in extent_bias
                            or partner == key or partner not in want or key in caps or partner in caps
                            or not radius_factors.get(ci, 1) or (w == HEAVY and key not in ends)):
                        continue
                    if cfg.get("keep_overlaps") and any(notes[k] in ("hidden", "partly_covered") for k in (key, partner)):
                        continue
                    left, right = info[ci][k], info[ci][partner[1]]
                    second = want[partner]
                    candidate = dict(left, Lout=path["Lout"], t=first["t"])
                    if not is_stroke_end(candidate, dict(right, t=second["t"])):
                        continue
                    prior, e_first = arcs[key]
                    following, e_second = arcs[partner]
                    angle = end_angle(contact(prior, left, "in"), contact(following, right, "out"))
                    aligned = 75 <= angle <= 105
                    oblique = w == HEAVY and key in ends and (key in moved or not aligned)
                    if oblique or not aligned:
                        skewed.add(key)
                        if w != HEAVY:
                            continue
                    if ci in corner_only:
                        continue
                    if aligned and not oblique and (cfg.get("only_skew_caps") or
                                    (e_first >= 0.8 * first["e"] and e_second >= 0.8 * second["e"])):
                        continue
                    before = arcs.get((ci, path["in_stop"]), (None, 0))[1]
                    after = arcs.get((ci, paths[partner]["out_stop"]), (None, 0))[1]
                    limits = (
                        min(path["Lin"] * 0.5, path["Lin"] - before) if before else path["Lin"] * 0.98,
                        min(paths[partner]["Lout"] * 0.5, paths[partner]["Lout"] - after)
                        if after else paths[partner]["Lout"] * 0.98,
                    )
                    width = min(first["t"], second["t"])
                    shallow = oblique and cfg.get("shallow_caps", False)
                    if shallow:
                        limits = tuple(min(limit, 1.2 * width) for limit in limits)
                    cap = cap_contacts(lambda e: walk(key, e, "in"), lambda e: walk(partner, e, "out"),
                                       limits, width, polys, refine_contacts=w == HEAVY, shallow=shallow)
                    if cap is None:
                        continue
                    pts, incoming, outgoing, (a, b) = cap
                    first_extent = min(a, path["Lout"] / 2)
                    second_extent = min(b, path["Lout"] / 2)
                    radius = math.dist(pts[0], pts[1])
                    if aligned and not oblique:
                        previous = max(e_first / first["tan_half"], e_second / second["tan_half"])
                        target = min(previous, 0.8 * max(first["rt"], second["rt"])) if w == HEAVY else previous
                        if radius < target:
                            continue
                    _, d1, land_in, cv_in, cs_in = incoming
                    _, d2, land_out, cv_out, cs_out = outgoing
                    left_arc, right_arc = split_cap(pts)
                    cap_radii[key] = cap_radii[partner] = radius
                    middle_tangent = unit(pts[2][0] - pts[1][0], pts[2][1] - pts[1][1])
                    end_segs = path["pout"]
                    caps[key] = (dict(pts=left_arc, land_in=land_in, land_out=None, d1=d1, d2=middle_tangent,
                                      cv_in=cv_in, cs_in=cs_in, cs_out=end_segs,
                                      cv_out=[(j + 1) % len(info[ci]) for j in end_segs]), first_extent)
                    caps[partner] = (dict(pts=right_arc, land_in=None, land_out=land_out, d1=middle_tangent, d2=d2,
                                          cv_in=[], cs_in=[], cv_out=cv_out, cs_out=cs_out), second_extent)
                    capped_contours.add(ci)
                    notes[key] = notes[partner] = ""
                arcs.update(caps)
                for key, d in want.items():
                    ci, k = key
                    row = info[ci][k]
                    path = paths[key]
                    arc, extent = arcs[key]
                    back, front = extent_bias.get((w, *key), (1.0, 1.0))
                    extent *= math.sqrt(back * front)
                    enter = contact(arc, row, "in")
                    exit_point = contact(arc, row, "out")
                    th = d.get("tan_half", 1) or 1
                    moved_to_end = key in moved and d["kind"] != "end"
                    open_end = (w, *key) in open_ends
                    extents = {} if back == front == 1 else {
                        "e_in": math.dist(row["v"], tuple(round(x) for x in enter[0])),
                        "e_out": math.dist(row["v"], tuple(round(x) for x in exit_point[0]))}
                    records.append(dict(
                        w=w, ci=ci, k=k, slot=slots[key], round_curve=arc is not None, kind="end" if moved_to_end else d["kind"], t=d["t"], ang=row["ang"],
                        moved_to_end=moved_to_end, stroke_end=key in ends and not open_end,
                        convex=row["convex"], e=extent, rt=ALLO_END_RATIO * d["t"] if moved_to_end else d["rt"], tan_half=th,
                        r=cap_radii.get(key, extent / th),
                        Lin=path["Lin"], Lout=path["Lout"], next_k=path["out_stop"],
                        in_corner=(ci, path["in_stop"]) in want,
                        out_corner=(ci, path["out_stop"]) in want,
                        len_in=row["len_in"], len_out=row["len_out"], note=notes[key] or ("open end" if open_end else ""), v=row["v"],
                        d1=row["d1"], d2=row["d2"], enter=enter, exit=exit_point,
                        capped=key in caps, skewed=key in skewed, **extents,
                    ))
            by_contour = [{} for _ in corner]
            for (ci, k), arc in arcs.items():
                by_contour[ci][k] = arc
            out[w, rond] = [emit_contour(c, corners, contour_arcs)
                            for c, corners, contour_arcs in zip(ex[w], corner, by_contour)]
            if rond == 50 and (w, 0) in out:
                for ci in capped_contours:
                    sharp, rounded = out[w, 0][ci], out[w, 100][ci]
                    regular = out[w, rond][ci]
                    out[w, rond][ci] = midpoint_contour(sharp, rounded, regular, ex[w], scale)
    return out, records, corner
