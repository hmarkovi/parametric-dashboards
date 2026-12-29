---
name: nvlax-correlation-pass1
description: Build the NVLAX Pass-1 correlation report for Yield, Vmin and SICC. Trigger on requests to compare baseline correlation lots, mimic CART Pass 1, or run a Visual-ID correlation across baseline and correlation test programs or operations.
---

# NVLAX Correlation Pass 1

## Purpose

Build a standalone Pass-1 correlation report for:
- Yield: interface bin, functional bin, switch counts and pareto
- Vmin: correlation-minus-baseline delta by domain/frequency/core
- SICC: correlation-minus-baseline percent delta
- Thermal: ILAS MaxDTS_C delta when available

Matching key: Visual ID only. TP and operation are filters and metadata, not matching keys.

## Entry Points

- Engine: `Scripts/parametric-analysis/correlation-tool/correlation_engine.py`
- Report builder: `Scripts/parametric-analysis/correlation-tool/correlation_report.py`
- Wrapper: `Scripts/parametric-analysis/correlation-tool/run_nvlax_correlation_pass1.ps1`
- All-bin AQUA config: `Scripts/data-pulling/weekly-aqua-pull/config/NVLAX_6248only_AllBins_ReportConfig.txt`

## Required Inputs

- baselineLots: list of lot names
- correlationLots: list of lot names
- optional baselineTp and correlationTp
- optional baselineOperations and correlationOperations
- optional baselineVids and correlationVids
- optional inputCsv for a saved AQUA/TRACE extraction

## Core Rule

CART-style pairing requires exactly one result per Visual ID on each side. If one Visual ID appears in more than one baseline or correlation row, keep one result and report duplicates. Units present on only one side are excluded.

TP and operation combinations do not decide pairing. They are retained and applied only as filters.

## Workflow

1. Resolve input lots and optional TP/operation filters.
2. If no inputCsv is supplied, run the all-bin AQUA config for the union of baseline and correlation lots.
3. Run `correlation_report.py` through `run_nvlax_correlation_pass1.ps1`.
4. Publish a standalone HTML to `Published\correlation-pass1`.
5. Return the direct `file:///` link.

## Report Tabs

- Matching: pair counts, unmatched units, duplicate warnings
- Yield: interface-bin and functional-bin pareto, switch counts and switch table
- Vmin: item median table, XY plot, delta distribution, per-lot medians and VF curve
- SICC: percent delta item table, XY plot, delta distribution and per-lot medians
- Thermal: ILAS MaxDTS_C delta table and plots

## Aqua Constraints

- AQUA primary source for all bins.
- Use `-lots` with the union of baseline and correlation lots.
- Operations are optional filters. Do not silently assume operation 6248.
- If lot data is missing or incomplete, report the coverage gap rather than expanding the query silently.

## Output Rules

- The report must be standalone HTML.
- Preserve raw TP/program and lot identifiers exactly.
- Report matched pairs and both unmatched populations.
- Add CSV export for the metric tables.
- Do not print or infer a root cause unless asked.
