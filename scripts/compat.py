"""Label-based compatibilisation of per-master pathops unions.

Each master is merged on its own.  Every output on-point gets a label from its
origin (original point, or n-th crossing of contour A with contour B along A).
The cyclic label sequences of the masters are merged into one supersequence;
labels a master lacks are collapsed onto the next present point (zero-length
segments), so all masters share one point structure and each master keeps its
exact union shape."""
import math

from union import deriv, ev, intersect, pathops_union, project, segments


def label_master(contours):
    segs = segments(contours)
    flat = [(ci, si, s) for ci, ss in enumerate(segs) for si, s in enumerate(ss)]
    out = pathops_union(contours)
    labelled = []
    crossings = {}
    for oc in out:
        lc = []
        for kind, p in oc:
            if kind == "off":
                lc.append(("off", p))
                continue
            lab = None
            for ci, si, s in flat:
                if math.dist(s[0], p) < 0.05:
                    lab = ("o", ci, si)
                    break
            if lab is None:
                near = []
                for ci, si, s in flat:
                    t, d = project(s, p)
                    if d < 0.5:
                        near.append((d, ci, si, t))
                near.sort()
                pair = None
                for a in range(len(near)):
                    for b in range(a + 1, len(near)):
                        if near[a][1:3] != near[b][1:3]:
                            pair = (near[a], near[b])
                            break
                    if pair:
                        break
                if pair is None:
                    return None, f"untraceable {p}"
                (_, ca, sa, ta), (_, cb, sb, tb) = pair
                if ca > cb:
                    ca, sa, ta, cb, sb, tb = cb, sb, tb, ca, sa, ta
                key = sa + ta
                lab = ["x", ca, cb, key]
                crossings.setdefault((ca, cb), []).append(lab)
            lc.append(("on", p, lab))
        labelled.append(lc)
    # a crossing is named by the contour the boundary arrives on and leaves on,
    # plus its order among such transitions along the arriving contour
    def contour_of(pt):
        best = None
        for ci, si, s in flat:
            t, d = project(s, pt)
            if best is None or d < best[0]:
                best = (d, ci, si + t)
        return best
    trans = {}
    for lc in labelled:
        n = len(lc)
        for i, it in enumerate(lc):
            if it[0] != "on" or it[2][0] != "x":
                continue
            prev = lc[(i - 1) % n][1]
            nxt = lc[(i + 1) % n][1]
            pin = ((prev[0] + it[1][0]) / 2, (prev[1] + it[1][1]) / 2)
            pout = ((nxt[0] + it[1][0]) / 2, (nxt[1] + it[1][1]) / 2)
            a = contour_of(pin)
            b = contour_of(pout)
            lab = it[2]
            lab[1], lab[2] = a[1], b[1]
            lab[3] = a[2]
            trans.setdefault((a[1], b[1]), []).append(lab)
    for k, labs in trans.items():
        labs.sort(key=lambda l: l[3])
        for r, l in enumerate(labs):
            l[3] = r
    for lc in labelled:
        occurrences = {}
        for i, it in enumerate(lc):
            if it[0] == "on":
                lab = tuple(it[2])
                occurrence = occurrences.get(lab, 0)
                occurrences[lab] = occurrence + 1
                lc[i] = ("on", it[1], lab if occurrence == 0 else (*lab, occurrence))
    return labelled, None


def supersequence(seqs, separate_conflicts=False):
    common = set.intersection(*(set(seq) for seq in seqs))
    if not common:
        return None
    start = next(label for label in seqs[0] if label in common)
    rot = [seq[seq.index(start):] + seq[:seq.index(start)] for seq in seqs]
    names = [{label: label for label in seq} for seq in seqs]
    pos = [0] * len(rot)
    out = []
    while any(pos[i] < len(rot[i]) for i in range(len(rot))):
        candidates = [rot[i][pos[i]] for i in range(len(rot)) if pos[i] < len(rot[i])]
        chosen = next((label for label in candidates
                       if not any(label in seq[pos[i]+1:] for i, seq in enumerate(rot))), None)
        if chosen is None:
            if not separate_conflicts:
                return None
            chosen = max(candidates, key=candidates.count)
            for i, seq in enumerate(rot):
                if chosen in seq[pos[i]+1:]:
                    alias = ("unpaired", i, chosen)
                    seq[seq.index(chosen)] = alias
                    names[i][alias] = chosen
        out.append(chosen)
        for i, seq in enumerate(rot):
            if pos[i] < len(seq) and seq[pos[i]] == chosen:
                pos[i] += 1
    return out, names


def compat_merge(group_orig, weights, separate_conflicts=False):
    lab = {}
    for w in weights:
        l, err = label_master(group_orig[w])
        if l is None:
            return None, err
        lab[w] = l
    counts = {w: len(lab[w]) for w in weights}
    if len(set(counts.values())) != 1:
        return None, f"contour counts {counts}"
    ref = weights[0]
    # match contours across masters by label overlap
    order = {}
    for w in weights:
        order[w] = []
        used = set()
        for rc in lab[ref]:
            rs = {it[2] for it in rc if it[0] == "on"}
            best = None
            for j, oc in enumerate(lab[w]):
                if j in used:
                    continue
                os_ = {it[2] for it in oc if it[0] == "on"}
                sc = len(rs & os_)
                if best is None or sc > best[0]:
                    best = (sc, j)
            if best is None or best[0] == 0:
                return None, "contour match"
            used.add(best[1])
            order[w].append(lab[w][best[1]])
    result = {w: [] for w in weights}
    for idx in range(len(lab[ref])):
        cons = {w: order[w][idx] for w in weights}
        # per master: list of on labels and following segment (control or None)
        info = {}
        for w in weights:
            c = cons[w]
            ons = [i for i, it in enumerate(c) if it[0] == "on"]
            seq = []
            seg = {}
            for a, i in enumerate(ons):
                j = ons[(a + 1) % len(ons)]
                ctrl = None
                if (i + 1) % len(c) != j:
                    ctrl = c[(i + 1) % len(c)][1]
                seq.append(c[i][2])
                seg[c[i][2]] = (c[i][1], ctrl)
            if len(set(seq)) != len(seq):
                return None, "duplicate labels"
            info[w] = (seq, seg)
        sequence = supersequence([info[w][0] for w in weights], separate_conflicts)
        if sequence is None:
            return None, "order conflict"
        sup, names = sequence
        for w, order_names in zip(weights, names):
            seq, original = info[w]
            active_labels = {label for label in sup if label in order_names}
            assigned = {label for label in active_labels if label[0] == "unpaired"}
            active_labels -= {order_names[label] for label in assigned}
            info[w] = (active_labels, {label: original[order_names[label]] for label in active_labels})
        # slot types: quad if any master has a real quad starting at that label
        n = len(sup)
        quad = [any(info[w][1].get(sup[k], (None, None))[1] is not None for w in weights) for k in range(n)]
        for w in weights:
            seq, seg = info[w]
            present = set(seq)
            pts = []
            # coordinate of each sup label: own, or collapse onto next present label
            coord = {}
            for k in range(n):
                if sup[k] in present:
                    coord[k] = seg[sup[k]][0]
            for k in range(n):
                if k not in coord:
                    j = k
                    while sup[j % n] not in present:
                        j += 1
                    coord[k] = seg[sup[j % n]][0]
            for k in range(n):
                p = coord[k]
                pts.append([p[0], p[1], 1])
                if quad[k]:
                    nxt = coord[(k + 1) % n]
                    if sup[k] in present:
                        # the real segment from this label in this master ends at the next
                        # present label; it is assigned to this slot only if the next sup label
                        # is present or collapsed onto that one.
                        ctrl = seg[sup[k]][1]
                        if ctrl is None:
                            ctrl = ((p[0] + nxt[0]) / 2, (p[1] + nxt[1]) / 2)
                    else:
                        ctrl = p
                    pts.append([ctrl[0], ctrl[1], 0])
            result[w].append(pts)
    return result, None
