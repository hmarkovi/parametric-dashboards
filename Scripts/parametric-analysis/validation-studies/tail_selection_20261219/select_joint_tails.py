"""Run the existing tail report with minimum-size, joint-tail coverage selection."""
from __future__ import annotations

import html
import importlib.util
import sys
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp

HERE = Path(__file__).resolve().parent
BASE = Path(r'C:\Users\hmarkovi\Downloads\parametric-dashboards\unit-selection\tail-units\build_tail_unit_selection.py')
OUT = Path(r'R:\Products\NVL\NVL-AX\Analysis\Unit selection PVT 20261219')
STEM = '20261219_highest_parameter_unit_selection'
THRESHOLD = 97.0
spec = importlib.util.spec_from_file_location('existing_tail_selection', BASE)
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)
coverage = []
original_build_metrics = b.build_metrics
population_cache = {}
fallback_vids = set()


def build_metrics_with_fallback(path):
    """Use recent per-program data for requested VIDs absent from the ALL snapshot."""
    path = Path(path)
    if path.name.startswith('Vmin_ByClassTP_ALL_'):
        all_data = original_build_metrics(path)
        requested = set((HERE / 'candidates.txt').read_text().split())
        absent = requested - set(all_data['VID'])
        if absent:
            import time
            cutoff = time.time() - 30 * 86400
            files = sorted(p for p in (b.WEEKLY / 'By-Class-TP-final').glob('NVLAX62A0H25*.csv')
                           if p.stat().st_mtime >= cutoff)
            extra = []
            for file in files:
                data = original_build_metrics(file)
                population_cache[file] = data
                extra.append(data[data['VID'].isin(absent)])
            if extra:
                extra_data = pd.concat(extra, ignore_index=True)
                fallback_vids.update(extra_data['VID'])
                print(f'Additional candidate VIDs found in recent per-program files: {len(fallback_vids)}', flush=True)
                all_data = pd.concat([extra_data, all_data], ignore_index=True)
        return all_data
    if path in population_cache:
        return population_cache[path].copy()
    return original_build_metrics(path)


def select_minimum(unit, metrics, stats, n_pick, tail_p):
    cand = unit[unit['Group'] == 'To choose from'].reset_index(drop=True)
    percentiles = {}
    tails = {}
    for metric in metrics:
        name, kind = metric
        p = np.array([b.pct_rank(stats[metric], x) for x in cand[f'{name}|{kind}']], dtype=float)
        percentiles[metric] = p
        tails[metric] = np.isfinite(p) & (p >= tail_p)
        stats[metric]['n_cand_tail'] = int(tails[metric].sum())
    targets = []
    for metric in metrics:
        vals = cand[f'{metric[0]}|{metric[1]}'].to_numpy(float)
        mask = np.isfinite(vals) & (vals == np.nanmax(vals)) if np.isfinite(vals).any() else np.zeros(len(vals), dtype=bool)
        weak = not tails[metric].any()
        targets.append((metric[0], metric[1], mask, weak, [metric]))
    # Pairs must occur on the SAME unit; UPM is handled as an independent shared-PU metric.
    for domain in [d['name'] for d in b.DOMAINS]:
        domain_metrics = [(domain, k) for k in ('sicc', 'vmin', 'dts') if (domain, k) in tails]
        for left, right in combinations(domain_metrics, 2):
            eligible = tails[left] & tails[right]
            strength = np.minimum(percentiles[left], percentiles[right])
            mask = eligible & (strength == np.max(strength[eligible])) if eligible.any() else eligible
            targets.append((domain, f'{left[1]} + {right[1]}', mask, False, [left, right]))
    feasible = [t for t in targets if t[2].any()]
    matrix = np.array([t[2] for t in feasible], dtype=float)
    # Prefer absolute individual maxima, then best P97 joint tails, then fewer units.
    n, m = len(cand), len(feasible)
    # x: unit selected; y: target covered. y <= sum of matching x.
    a = np.zeros((m + 1, n + m))
    a[:m, :n] = matrix
    a[:m, n:] = -np.eye(m)
    a[m, :n] = 1
    weights = [(m + 1 if len(target[4]) == 1 else 1) * (n_pick + 1) for target in feasible]
    objective = np.r_[np.ones(n), -np.asarray(weights, dtype=float)]
    result = milp(objective, integrality=np.ones(n + m), bounds=Bounds(np.zeros(n + m), np.ones(n + m)),
                  constraints=LinearConstraint(a, np.r_[np.zeros(m), -np.inf], np.r_[np.full(m, np.inf), n_pick]),
                  options={'time_limit': 180})
    if not result.success:
        raise RuntimeError(f'Optimization did not prove an optimum: {result.message}')
    selected = np.flatnonzero(result.x[:n] > .5)
    if not len(selected):
        raise RuntimeError('No units were selected')
    selected = sorted(selected, key=lambda i: (-int(sum(t[2][i] for t in feasible)), cand.at[i, 'VID']))
    info = []
    for name, kind, mask, weak, components in targets:
        hits = [i for i in selected if mask[i]]
        detail = ', '.join(f"{cand.at[i, 'VID']} (" + ', '.join(f"{b.KIND_LAB[k]} {b.fmt_val(k, cand.at[i, f'{name}|{k}'])}, P{percentiles[(name, k)][i]:.2f}" for _, k in components) + ')' for i in hits)
        if len(components) == 1:
            note = 'highest available; at or below P97' if weak else 'highest available; above P97'
        else:
            note = 'strongest joint tail above P97' if mask.any() else 'no matched candidate above P97 jointly'
        thresholds = ', '.join(f"{b.KIND_LAB[k]} {b.fmt_val(k, np.percentile(stats[(name, k)]['sorted'], THRESHOLD))}" for _, k in components)
        coverage.append({'Domain': name, 'Target': kind, 'Population P97 values': thresholds, 'Candidate matches': int(mask.sum()), 'Selected matches': len(hits), 'Selected VIDs and percentiles': detail, 'Interpretation': note})
    print(f'OPTIMUM selected={len(selected)} max={n_pick} representable={len(feasible)} covered={sum(any(t[2][i] for i in selected) for t in feasible)}', flush=True)
    return cand.iloc[selected], None


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    # nextafter expresses a strict greater-than test with the existing >= predicate.
    b.TAIL_P = np.nextafter(THRESHOLD, np.inf)
    b.coverage_select = select_minimum
    b.build_metrics = build_metrics_with_fallback
    sys.argv = [str(BASE), '--units-file', str(HERE / 'candidates.txt'), '--select-mode', 'coverage', '--n-suggest', '20', '--pop-days', '30', '--out-dir', str(OUT), '--stem', STEM]
    b.main()
    cov = pd.DataFrame(coverage)
    cov.to_csv(OUT / f'{STEM}_joint_coverage.csv', index=False)
    all_units = pd.read_csv(OUT / f'{STEM}_all_selected_units.csv')
    requested = [s.strip() for s in (HERE / 'candidates.txt').read_text().splitlines() if s.strip()]
    matched = set(all_units['VISUAL_ID'])
    missing = [vid for vid in requested if vid not in matched]
    coverage_html = cov.to_html(index=False, escape=True, classes='small', border=0)
    report = OUT / f'{STEM}.html'
    text = report.read_text(encoding='utf-8')
    text = text.replace('Coverage selection: greedy set cover so that every domain x parameter', 'Individual-parameter summary (see joint coverage above): selection considers every domain x parameter')
    text = text.replace('has at least one selected unit, then a second, etc.', 'is represented when possible; pairs require both high values in the same unit.')
    text = text.replace('best available: no candidate at/above P90', 'no matched candidate above P97; no substitute selected')
    text = text.replace('at or above the population P97', 'above the population P97')
    text = text.replace('at/above threshold', 'above threshold')
    text = text.replace('orange &ge; P90, red &ge; P97.5', 'orange &gt; P97, red &ge; P97.5')
    text = text.replace('Score column is the SICC+DTS z-sum, used only as a tie-breaker.', 'Score column is the SICC+DTS z-sum; it does not determine this optimized selection.')
    insertion = (
        '<h3>Highest available parameter values and strongest joint tails</h3>'
        '<p>For each domain and parameter, select a unit with the highest measured candidate value, even if its '
        'population percentile is at or below P97; these cases are explicitly marked. For each SICC/Vmin/DTS '
        'pair in the same domain, joint tail requires both percentiles strictly above P97 on one unit; '
        'the strongest qualifying unit maximizes the lower of its two percentiles. Ties are interchangeable. '
        'Within the 20-unit limit, optimization prioritizes covering individual maxima, then the strongest '
        'joint tails, then minimizes unit count. Missing joint tails are not replaced with separately high units. '
        'These statements apply only to matched candidates with measured values; missing candidates and missing '
        'measurements are not evidence of a non-tail result. FEM/UPM is included once per shared power unit. '
        'Tail percentiles are marginal, not population joint percentiles; tied values use the right-inclusive '
        'empirical percentile and can qualify at the numerical P97 value. Core/Atom values are independently maximized across instances, so a joint high '
        'does not establish that the same core or atom produced both values. When a VID has multiple lots or '
        'programs the established workflow averages its values across runs before selection; joint highs are '
        'therefore not necessarily from the same run. Population unit-runs from different programs are pooled.</p>'
        f'<p>Requested {len(requested)} distinct VIDs; matched {len(matched)}; '
        f'{len(fallback_vids)} missing from the ALL snapshot were recovered from recent per-program files. '
        f'Not found in these candidate sources: {html.escape(", ".join(missing) if missing else "none")}.</p>' + coverage_html
    )
    text = text.replace('runs from Vmin_ByClassTP_ALL_20261219.csv', 'runs from the ALL snapshot or recent per-program files')
    text = text.replace('<h3>Suggested tail units (', insertion + '<h3>Suggested tail units (', 1)
    report.write_text(text, encoding='utf-8')
    (HERE / f'{STEM}.html').write_text(text, encoding='utf-8')
    print('MISSING:', ', '.join(missing) if missing else 'none')
    print('COVERAGE:')
    print(cov[['Domain', 'Target', 'Candidate matches', 'Selected matches', 'Interpretation']].to_string(index=False))
    print('CHOSEN:', ', '.join(all_units.loc[all_units.Suggested, 'VISUAL_ID']))


if __name__ == '__main__':
    main()
