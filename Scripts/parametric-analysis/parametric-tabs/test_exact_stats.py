"""Exact statistics blocks: pooled blocks must equal the statistics of the pooled raw units."""

import unittest

import numpy as np

import exact_stats as ex


def raw_fit(x, y):
    a, b = np.polyfit(x, y, 1)
    resid = y - (a * x + b)
    return a, b, 1 - (resid ** 2).sum() / ((y - y.mean()) ** 2).sum()


class ExactStatsTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        self.parts = []
        for n, off in ((1500, 0.0), (40, 0.02), (3000, -0.01)):
            x = rng.normal(0.95, 0.02, n)
            y = np.round(0.6 - 0.3 * (x - 0.95) + off + rng.normal(0, 0.01, n), 3)
            y[rng.random(n) < 0.1] = np.nan
            self.parts.append((x, y))

    def blocks(self, parts):
        out = []
        for x, y in parts:
            ok = np.isfinite(y)
            out.append(ex.make_block(y[ok], kind=ex.LIN, scale=1e4, x=x[ok], fy=y[ok]))
        return out

    def test_pooled_quantiles_and_fit_equal_raw_pooled(self):
        pooled = ex.Pooled(self.blocks(self.parts), ex.LIN, 1e4)
        x = np.concatenate([p[0][np.isfinite(p[1])] for p in self.parts])
        y = np.concatenate([p[1][np.isfinite(p[1])] for p in self.parts])
        self.assertEqual(pooled.n, y.size)
        for q in (0.05, 0.25, 0.5, 0.75, 0.95):
            self.assertAlmostEqual(pooled.quantile(q), float(np.quantile(y, q)), places=9)
        a, b, r2 = raw_fit(x, y)
        fa, fb, fr2, lo, hi = pooled.fit(5)
        self.assertAlmostEqual(fa, a, places=8)
        self.assertAlmostEqual(fb, b, places=8)
        self.assertAlmostEqual(fr2, r2, places=8)
        self.assertEqual((lo, hi), (float(x.min()), float(x.max())))

    def test_single_program_block_matches_that_program_only(self):
        x, y = self.parts[1]
        ok = np.isfinite(y)
        pooled = ex.Pooled([self.blocks(self.parts)[1]], ex.LIN, 1e4)
        self.assertEqual(pooled.n, int(ok.sum()))
        self.assertAlmostEqual(pooled.quantile(0.5), float(np.median(y[ok])), places=9)

    def test_log_grid_pools_within_bin_width(self):
        rng = np.random.default_rng(3)
        y = np.exp(rng.normal(0.0, 0.2, 5000))
        pooled = ex.Pooled([ex.make_block(y[:2000], kind=ex.LOG, scale=1e4), ex.make_block(y[2000:], kind=ex.LOG, scale=1e4)], ex.LOG, 1e4)
        for q in (0.05, 0.5, 0.95):
            self.assertLess(abs(pooled.quantile(q) / float(np.quantile(y, q)) - 1), 2.5e-4)

    def test_dense_and_sparse_encodings_round_trip(self):
        for keys in (np.array([5, 5, 6, 8, 8, 8]), np.array([1, 1000, 1000, 90000])):
            k, c = ex.decode_hist(ex.encode_hist(keys))
            self.assertEqual(dict(zip(k.tolist(), c.tolist())), {int(a): int((keys == a).sum()) for a in np.unique(keys)})

    def test_too_few_points_gives_no_fit(self):
        x = np.array([0.9, 0.91, 0.92])
        self.assertIsNone(ex.Pooled([ex.make_block(x, kind=ex.LIN, scale=1e4, x=x, fy=x)], ex.LIN, 1e4).fit(5))

    def test_group_index_aligns_ratio_subset_with_program_subset(self):
        ratio = np.array([1.1, 1.2, 1.3, 1.4])
        program = np.array([0, 1, 0, 1], dtype=np.int16)
        grouped = ex.group_index(program)
        pooled_by_program = {
            int(pi): np.median(ratio[pos])
            for pi, pos in grouped
        }
        self.assertAlmostEqual(pooled_by_program[0], 1.2, places=12)
        self.assertAlmostEqual(pooled_by_program[1], 1.3, places=12)


if __name__ == "__main__":
    unittest.main()
