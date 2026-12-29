# NVLAX_Parametric / 10_Analysis

Ad-hoc analyses built on the weekly By-Class-TP-final data. Scripts only; generated HTML and CSV outputs are not committed.

## dts-vmin-fem

NVLAX 25M and later, Classhot: ILAS Vmin (Atom 4.6 GHz, Core 5.4 GHz) versus CDIE FEM
(`UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U5` / 9154), coloured by the ILAS MaxDTS_C of the Vmin-setting instance.

| Script | Purpose |
|---|---|
| `build_vmin_fem_dts_heat.py` | Interactive HTML report: per-core tick boxes, linear fit, 90% density ellipse, residual-vs-DTS graph, setter and outlier tables, P(hot) per FEM quantile bucket (10 buckets, DTS > 123.2 C). |
| `hot_by_fem_buckets.py` | P(hot) per FEM quantile table with a configurable bucket count (default 5) and a bucket-count robustness check. Prints markdown, writes no HTML. |

```
python build_vmin_fem_dts_heat.py                 # HTML to R:\Products\NVL\NVL-AX\Analysis\2026_51_DTS Cores and Atom uniformity
python hot_by_fem_buckets.py --buckets 5
python hot_by_fem_buckets.py --buckets 10 --robust 3 5 10 20
```

Scope: CLASSHOT records only, engineering programs (`X##`) dropped, latest record per VISUAL_ID preferring records with ILAS data.
Input: `R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final\NVLAX62A0H25{M0,M1,M2,N0,N1}.csv`.
Requires Python with pandas, numpy, scipy and plotly.
