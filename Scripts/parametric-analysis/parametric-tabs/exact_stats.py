"""Exact full-sample statistics blocks for the parametric tabs page.

The page cannot embed every unit (hundreds of thousands), so graphs plot a deterministic sample while every statistic
(counts, medians, percentiles, linear fits, quadrant counts, pooled/aggregated results) is computed from ALL units and
embedded as additive blocks:

  n            units with a valid value
  h            histogram of the values on an integer grid (dense {"d": [k0, c0, c1, ...]} or sparse {"s": [k, c, k, c, ...]})
  nf, sx, sy, sxx, sxy, syy, x0, x1
               least-squares sums over the units that also have an abscissa (UPM inside the +-3 sigma window); fits of any
               program combination are rebuilt from these sums, so a pooled or aggregated fit equals the fit of the pooled units
  q            optional exact [p5, median, p95] of the raw values (single-program blocks; pooled blocks use the histogram)

Grids: "lin" key = round(value * scale), value = key / scale (exact for data already rounded to that many decimals);
"log" key = round(log10(value) * scale) (relative bin width ~ 2.3 / scale, used for continuous SICC currents).
The page (report_template.html) re-implements the same decoding, merging, quantile and fit formulas.
"""
from __future__ import annotations

import math

import numpy as np

LIN, LOG = "lin", "log"


def grid_keys(values: np.ndarray, kind: str, scale: float) -> np.ndarray:
    v = np.asarray(values, dtype=float)
    return np.rint((np.log10(v) if kind == LOG else v) * scale).astype(np.int64)


def grid_values(keys: np.ndarray, kind: str, scale: float) -> np.ndarray:
    k = np.asarray(keys, dtype=float) / scale
    return np.power(10.0, k) if kind == LOG else k


def encode_hist(keys: np.ndarray) -> dict:
    """Smallest of a dense run-length-free count array and a sparse (key, count) list."""
    if len(keys) == 0:
        return {"s": []}
    u, c = np.unique(keys, return_counts=True)
    span = int(u[-1] - u[0]) + 1
    if span + 1 <= 2 * len(u):
        dense = np.zeros(span, dtype=np.int64)
        dense[u - u[0]] = c
        return {"d": [int(u[0])] + dense.tolist()}
    flat = np.empty(2 * len(u), dtype=np.int64)
    flat[0::2], flat[1::2] = u, c
    return {"s": flat.tolist()}


def decode_hist(h: dict) -> tuple[np.ndarray, np.ndarray]:
    if "d" in h:
        k0, counts = h["d"][0], np.asarray(h["d"][1:], dtype=np.int64)
        keys = k0 + np.arange(len(counts), dtype=np.int64)
        nz = counts > 0
        return keys[nz], counts[nz]
    a = np.asarray(h["s"], dtype=np.int64)
    return a[0::2], a[1::2]


def make_block(y: np.ndarray, *, kind: str, scale: float, x: np.ndarray | None = None, fy: np.ndarray | None = None,
               exact_q: bool = False, nd: int = 6) -> dict:
    """Block of the valid values `y`; (x, fy) are the aligned fit abscissa / ordinate (non-finite x = not in the fit)."""
    y = np.asarray(y, dtype=float)
    out: dict = {"n": int(y.size), "h": encode_hist(grid_keys(y, kind, scale)) if y.size else {"s": []}}
    if exact_q and y.size:
        out["q"] = [round(float(v), nd) for v in np.quantile(y, [0.05, 0.5, 0.95])]
    if x is not None:
        xf, yf = np.asarray(x, dtype=float), np.asarray(fy, dtype=float)
        m = np.isfinite(xf) & np.isfinite(yf)
        out["nf"] = int(m.sum())
        if m.any():
            xs, ys = xf[m], yf[m]
            out.update(sx=float(xs.sum()), sy=float(ys.sum()), sxx=float((xs * xs).sum()), sxy=float((xs * ys).sum()),
                       syy=float((ys * ys).sum()), x0=float(xs.min()), x1=float(xs.max()))
    return out


def group_index(prog: np.ndarray) -> list[tuple[int, np.ndarray]]:
    """[(program index, positions in `prog`)] for every program present."""
    prog = np.asarray(prog)
    if prog.size == 0:
        return []
    order = np.argsort(prog, kind="stable")
    ps = prog[order]
    cuts = np.flatnonzero(np.diff(ps)) + 1
    starts, ends = np.concatenate(([0], cuts)), np.concatenate((cuts, [ps.size]))
    return [(int(ps[s]), order[s:e]) for s, e in zip(starts, ends)]


def blocks_by_prog(y: np.ndarray, prog: np.ndarray, *, kind: str, scale: float, x: np.ndarray | None = None,
                   fy: np.ndarray | None = None, exact_q: bool = False) -> dict[str, dict]:
    """{program index as text: block} of the valid values `y` (`prog` aligned with `y`)."""
    return {str(p): make_block(y[idx], kind=kind, scale=scale, x=None if x is None else x[idx],
                               fy=None if fy is None else fy[idx], exact_q=exact_q)
            for p, idx in group_index(prog)}


class Pooled:
    """Sum of blocks (any set of programs) with the quantile / fit rules the page uses."""

    def __init__(self, blocks, kind: str, scale: float, with_hist: bool = True):
        self.kind, self.scale = kind, scale
        self.n = 0
        self.nf = 0
        self.sums = dict(sx=0.0, sy=0.0, sxx=0.0, sxy=0.0, syy=0.0)
        self.x0, self.x1 = math.inf, -math.inf
        ks, cs = [], []
        for b in blocks:
            if not b:
                continue
            self.n += b["n"]
            self.nf += b.get("nf", 0)
            for k in self.sums:
                self.sums[k] += b.get(k, 0.0)
            if b.get("nf"):
                self.x0, self.x1 = min(self.x0, b["x0"]), max(self.x1, b["x1"])
            if with_hist:
                keys, counts = decode_hist(b["h"])
                ks.append(keys)
                cs.append(counts)
        if with_hist and ks:
            allk, inv = np.unique(np.concatenate(ks), return_inverse=True)
            self.keys = allk
            self.counts = np.bincount(inv, weights=np.concatenate(cs)).astype(np.int64)
        else:
            self.keys = np.zeros(0, dtype=np.int64)
            self.counts = np.zeros(0, dtype=np.int64)
        self.values = grid_values(self.keys, kind, scale)
        self.cum = np.cumsum(self.counts)

    def quantile(self, q: float) -> float:
        """numpy 'linear' quantile of the binned values."""
        if self.n == 0:
            return float("nan")
        pos = (self.n - 1) * q
        lo, hi = int(math.floor(pos)), int(math.ceil(pos))
        vlo = self.values[np.searchsorted(self.cum, lo, side="right")]
        vhi = self.values[np.searchsorted(self.cum, hi, side="right")]
        return float(vlo + (vhi - vlo) * (pos - lo))

    def count_above(self, threshold: float) -> int:
        return int(self.counts[self.values > threshold].sum())

    def fit(self, min_fit: int):
        """(slope, intercept, r2, lo, hi) from the sums; None below `min_fit` points or without an x range."""
        if self.nf < min_fit or self.x1 - self.x0 < 1e-9:
            return None
        s = self.sums
        mx, my = s["sx"] / self.nf, s["sy"] / self.nf
        sxx, sxy, syy = s["sxx"] - s["sx"] * mx, s["sxy"] - s["sx"] * my, s["syy"] - s["sy"] * my
        if sxx <= 0:
            return None
        a = sxy / sxx
        r2 = (sxy * sxy) / (sxx * syy) if syy > 0 else float("nan")
        return a, my - a * mx, r2, self.x0, self.x1
