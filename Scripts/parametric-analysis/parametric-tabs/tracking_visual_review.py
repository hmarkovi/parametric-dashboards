"""Create an isolated visual manager review from the validated 25M10 dry run.

This never modifies POR data, report configuration, site, notes, or previous
previews. All indicators are provisional comparisons, not approval thresholds.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import re
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

import build_parametric_tabs as dashboard
import tracking_manager_review as manager
from tracking_rollup_preview import file_hash

ROOT = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\Parametric dashboard")
INPUT = ROOT / "25m10_review_v9"
OUTPUT = ROOT / "25m10_visual_review_v1"
LEGACY_CSV = Path(r"R:\Products\NVL\NVL-AX\PreSi models\PreSi Parameters\2026_45_NVLAX_PreSi_WW39_SICC_CDYN.csv")
HEADERS = ("Parameter", "Domain", "Corner", "Frequency [GHz]", "Socket", "Pre-Si target", "Post-Si actual",
           "Limiting module", "Total guardband [mV]", "Next steps", "Help needed")
DOMAIN_TOKEN = {v: k for k, v in manager.DOMAIN_LABEL.items()}
FREQ_RX = re.compile(r"^\s*(\d+(?:\.\d+)?)\s+GHz\s+(LFM|HFM|TFM)\s+\[(F\d+)\]\s+\[V\]\s*$")
EPSILON = Decimal("0.000000000001")  # Excel floating point serialization, not frequency interpolation
THRESHOLD = Decimal("0.10")


def as_decimal(value: object) -> Decimal | None:
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def gap_status(pre: object, post: object) -> tuple[str, Decimal | None]:
    """PPT ±10% visual rule, shown only as an indicative relative gap."""
    target, actual = as_decimal(pre), as_decimal(post)
    if target is None or actual is None or target <= 0 or actual < 0:
        return "unavailable", None
    gap = (actual - target) / target
    if gap > THRESHOLD:
        return "above", gap
    if gap < -THRESHOLD:
        return "below", gap
    return "within", gap


def exact_csv_targets(path: Path | None, model_id: str) -> dict[tuple[str, Decimal], set[Decimal]]:
    """Read explicit, model-identified VF points; never accept an older CSV model.

    CSV contract: Domain, Frequency_GHz, PreSi_Vmin_V, Model_ID. Unknown schemas
    or a different model revision are rejected rather than silently substituted.
    """
    if path is None:
        return {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"Domain", "Frequency_GHz", "PreSi_Vmin_V", "Model_ID"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise ValueError("PreSi VF CSV lacks Domain, Frequency_GHz, PreSi_Vmin_V or Model_ID")
        out: dict[tuple[str, Decimal], set[Decimal]] = {}
        for row in reader:
            if row["Model_ID"].strip().upper() != model_id.upper():
                raise ValueError("PreSi VF CSV model does not match the selected workbook revision")
            domain = row["Domain"].strip().upper()
            freq, voltage = as_decimal(row["Frequency_GHz"]), as_decimal(row["PreSi_Vmin_V"])
            if not domain or freq is None or voltage is None or freq <= 0 or voltage <= 0:
                raise ValueError("Invalid PreSi VF CSV value")
            out.setdefault((domain, freq), set()).add(voltage)
        return out


def resolve_target(domain: str, freq: Decimal, csv_targets: dict, workbook_vf: dict,
                   interpolated: object) -> tuple[str, str]:
    """Exact compatible CSV -> exact workbook -> existing in-range interpolation."""
    token = DOMAIN_TOKEN.get(domain, domain).upper()
    model_token = dashboard.POSTSI_TO_PRESI.get(token, token)
    csv_values = csv_targets.get((token, freq), set()) | csv_targets.get((domain.upper(), freq), set())
    if len(csv_values) > 1:
        return "N/A", "conflicting_csv_values"
    if len(csv_values) == 1:
        return str(next(iter(csv_values))), "csv_exact"
    candidates = set()
    for f, values in workbook_vf.get(model_token, {}).items():
        if abs(f - freq) <= EPSILON:
            candidates.update(values)
    if len(candidates) > 1:
        return "N/A", "conflicting_workbook_values"
    if len(candidates) == 1:
        return str(next(iter(candidates))), "workbook_exact"
    inter = as_decimal(interpolated)
    if inter is not None:
        return str(inter), "report_interpolated_within_curve"
    return "N/A", "target_unavailable"


def convert_rows(original: list[dict], csv_targets: dict, workbook_vf: dict) -> tuple[list[dict], list[dict]]:
    rows, provenance = [], []
    for r in original:
        desc = r["Description"]
        corner, freq, metric = "—", "—", desc
        target, status = r["Pre-Si target"], "existing_ww46_model_value"
        if r["Parameter"] == "Vmin":
            m = FREQ_RX.fullmatch(desc)
            if not m:
                raise ValueError("Unexpected Vmin description; cannot split corner and frequency")
            freq, corner, flow = m.group(1), m.group(2), m.group(3)
            metric = f"{flow} · Vmin [V]"
            target, status = resolve_target(r["Domain"], Decimal(freq), csv_targets, workbook_vf, target)
        row = {"Parameter": r["Parameter"], "Domain": r["Domain"], "Corner": corner, "Frequency [GHz]": freq,
               "Socket": r["Socket"], "Pre-Si target": target, "Post-Si actual": r["Post-Si actual"],
               "Limiting module": r["Limiting module"], "Total guardband [mV]": r["Total guardband [mV]"],
               "Next steps": r["Next steps"], "Help needed": r["Help needed"]}
        if tuple(row) != HEADERS:
            raise ValueError("Unexpected output schema")
        rows.append(row)
        provenance.append({"parameter": row["Parameter"], "domain": row["Domain"], "corner": corner,
                           "frequency_ghz": freq, "metric_description": metric, "target_source": status})
    return rows, provenance


def fmt_decimal(value: str, digits: int = 3) -> str:
    d = as_decimal(value)
    if d is None:
        return value if value and value != "—" else "—"
    return f"{d:.{digits}f}".rstrip("0").rstrip(".")


def render_html(rows: list[dict], provenance: list[dict], metadata: dict) -> str:
    e = lambda value: html.escape(str(value), quote=True)
    counts = {name: Counter() for name in ("vmin", "power")}
    sections: dict[str, list[str]] = {"vmin": [], "power": []}
    for row, prov in zip(rows, provenance, strict=True):
        section = "vmin" if row["Parameter"] == "Vmin" else "power"
        status, gap = gap_status(row["Pre-Si target"], row["Post-Si actual"])
        counts[section][status] += 1
        cls = {"above": "above", "below": "below", "within": "within", "unavailable": "unknown"}[status]
        label = {"above": "Above +10%", "below": "Below −10%", "within": "Within ±10%", "unavailable": "No comparison"}[status]
        gaptext = f"{gap * 100:+.1f}%" if gap is not None else "—"
        desc = prov["metric_description"]
        target_marker = "<span class='target-mark' title='In-range linear interpolation from WW46 VF curve'>†</span>" if prov["target_source"] == "report_interpolated_within_curve" else ""
        # Put the compact gap indication inside Post-Si, not in an additional table column.
        values = [f"<span class='param {section}'>{e(row['Parameter'])}</span>",
                  f"<strong>{e(row['Domain'])}</strong><small>{e(desc)}</small>",
                  f"<span class='corner'>{e(row['Corner'])}</span>", e(fmt_decimal(row["Frequency [GHz]"])), e(row["Socket"]),
                  f"{e(fmt_decimal(row['Pre-Si target'], 4))}{target_marker}",
                  f"<div class='result {cls}'><b>{e(fmt_decimal(row['Post-Si actual'], 4))}</b><span>{e(label)} · {e(gaptext)}</span></div>",
                  e(row["Limiting module"] or "—"), e(fmt_decimal(row["Total guardband [mV]"], 2)),
                  f"<span class='manual'>{e(row['Next steps'] or '—')}</span>",
                  f"<span class='manual'>{e(row['Help needed'] or '—')}</span>"]
        sections[section].append("<tr>" + "".join("<td>" + x + "</td>" for x in values) + "</tr>")
    header = "".join(f"<th scope='col'>{e(name)}</th>" for name in HEADERS)
    def panel(name, title, caption):
        c = counts[name]
        cards = "".join(f"<div class='stat {cls}'><b>{n}</b><span>{text}</span></div>" for cls, n, text in (
            ("above", c["above"], "Above +10%"), ("within", c["within"], "Within ±10%"),
            ("below", c["below"], "Below −10%"), ("unknown", c["unavailable"], "No comparison")))
        hidden = " hidden" if name != "vmin" else ""
        return (f"<section class='panel' id='panel-{name}' role='tabpanel' aria-labelledby='tab-{name}'{hidden}>"
                f"<div class='panel-heading'><div><h2>{e(title)}</h2><p>{e(caption)}</p></div><div class='stats'>{cards}</div></div>"
                f"<div class='table-wrap' tabindex='0' aria-label='{e(title)} table'><table><thead><tr>{header}</tr></thead>"
                f"<tbody>{''.join(sections[name])}</tbody></table></div></section>")
    html_page = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>NVLAX 25M10 | Parametric review</title>
<style>
:root{font-family:Segoe UI,Arial,sans-serif;color:#14263c;background:#eef3f8;font-size:14px}*{box-sizing:border-box}body{margin:0}.app{height:100vh;min-height:460px;display:flex;flex-direction:column;overflow:hidden}.top{background:linear-gradient(115deg,#102b4b,#154d72);color:white;padding:16px 24px 12px}.eyebrow{font-size:11px;letter-spacing:.13em;text-transform:uppercase;opacity:.75;font-weight:700}h1{font-size:22px;margin:5px 0}.subtitle{color:#d8eaf7;margin:0;font-size:12px}.subbar{display:flex;align-items:center;gap:14px;padding:10px 24px;background:white;border-bottom:1px solid #d5e0eb;flex-wrap:wrap}.tabs{display:flex;gap:6px;margin-right:auto}.tab{border:0;background:#edf3f8;color:#354b64;font-weight:700;padding:10px 18px;border-radius:8px;cursor:pointer}.tab[aria-selected=true]{background:#164f79;color:#fff}.legend{display:flex;gap:10px;align-items:center;font-size:11px;color:#52677b}.sw{width:9px;height:9px;border-radius:50%;display:inline-block;margin-right:4px}.sw.red{background:#ce4545}.sw.green{background:#16836a}.sw.blue{background:#277bb3}.sw.gray{background:#8c9aaa}.content{flex:1;min-height:0;padding:13px 24px 18px}.panel{height:100%;display:flex;flex-direction:column;min-height:0}.panel[hidden]{display:none}.panel-heading{display:flex;gap:16px;justify-content:space-between;align-items:center;margin-bottom:10px;flex-wrap:wrap}h2{font-size:18px;margin:0 0 3px}.panel-heading p{margin:0;color:#627487;font-size:11px}.stats{display:flex;gap:8px}.stat{min-width:105px;background:white;padding:6px 12px;border:1px solid #d8e2eb;border-radius:9px;display:flex;align-items:center;gap:8px}.stat b{font-size:19px}.stat span{font-size:10px;line-height:1.2;color:#596c80}.stat.above b{color:#b82e36}.stat.below b{color:#146a9e}.stat.within b{color:#087a5a}.stat.unknown b{color:#687c8f}.table-wrap{flex:1;min-height:0;overflow:auto;background:white;border:1px solid #d8e2eb;border-radius:10px;box-shadow:0 5px 20px #25476610}table{width:100%;min-width:1220px;border-collapse:separate;border-spacing:0;font-size:12px}th{position:sticky;top:0;z-index:1;background:#edf3f8;text-align:left;color:#53687d;font-size:10px;letter-spacing:.035em;text-transform:uppercase;white-space:nowrap}th,td{padding:9px 10px;border-bottom:1px solid #edf1f5;vertical-align:middle}tbody tr:hover{background:#f7faff}td:nth-child(2){min-width:125px}td:nth-child(5),td:nth-child(6),td:nth-child(7){white-space:nowrap}td:nth-child(8){max-width:180px;overflow-wrap:anywhere}td:nth-child(10),td:nth-child(11){min-width:110px;color:#9eacb8}small{display:block;color:#718396;font-size:10px;margin-top:3px}.param{font-size:10px;color:#185681;background:#e8f2f9;border-radius:5px;padding:4px 6px;font-weight:700}.param.power{color:#6b4c91;background:#f1ecf7}.corner{font-weight:700;color:#33536f}.result{border-left:3px solid transparent;padding:4px 7px;border-radius:3px;min-width:130px}.result b{font-size:13px}.result span{display:block;font-size:10px;margin-top:2px}.result.above{background:#fff0f0;border-color:#cf444a;color:#a52a31}.result.below{background:#ebf6fe;border-color:#2982ba;color:#1b678e}.result.within{background:#e8f8f1;border-color:#1b9370;color:#08765a}.result.unknown{background:#f0f3f6;border-color:#a6b1bd;color:#67798a}.manual{color:#a7b3bf}.target-mark{font-size:10px;color:#5a6c85;margin-left:2px}.footer{padding:7px 24px;color:#64778a;font-size:10px;background:#fff;border-top:1px solid #d8e2eb}@media(max-width:850px){.content{padding:10px}.top{padding:12px}.subbar{padding:8px}.stats{flex-wrap:wrap}.legend{display:none}}
</style></head><body><main class="app"><header class="top"><div class="eyebrow">NVLAX · Manager review · Dry run</div><h1>Parametric tracking</h1><p class="subtitle">25M10 · 25M10 source cohort · WW46 model · Provisional comparison · Next steps & help are read-only in this preview</p></header>
<div class="subbar"><div class="tabs" role="tablist" aria-label="Parametric sections"><button class="tab" id="tab-vmin" role="tab" aria-selected="true" aria-controls="panel-vmin">Vmin</button><button class="tab" id="tab-power" role="tab" aria-selected="false" aria-controls="panel-power">SICC + CDYN</button></div><div class="legend"><span><i class="sw red"></i>Above +10%</span><span><i class="sw green"></i>Within ±10%</span><span><i class="sw blue"></i>Below −10%</span><span><i class="sw gray"></i>Unavailable</span></div></div><div class="content">"""
    html_page += panel("vmin", "Vmin · frequency corners", "Guardband: FV model − carried-forward raw Vmin. † Target interpolated within WW46 curve.")
    html_page += panel("power", "SICC + CDYN", "CDYN tester-reference conditions are not yet verified against the model; gaps are indicative only.")
    html_page += """</div><footer class="footer">Color shows relative difference to Pre-Si, not pass/fail. Gray = no valid comparison. Values and mappings require review; no production data or notes were changed.</footer></main>
<script>for(const id of ['vmin','power'])document.getElementById('tab-'+id).addEventListener('click',()=>{for(const t of ['vmin','power']){const on=t===id;document.getElementById('tab-'+t).setAttribute('aria-selected',String(on));document.getElementById('panel-'+t).hidden=!on;}});</script></body></html>"""
    return html_page


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=INPUT)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    parser.add_argument("--presi-vf-csv", type=Path, default=None,
                        help="Compatible WW46 CSV with Domain,Frequency_GHz,PreSi_Vmin_V,Model_ID columns")
    args = parser.parse_args()
    src_csv = args.input_dir / "tracking_table_25M10_manager_preview.csv"
    src_meta = args.input_dir / "tracking_table_25M10_review_metadata.json"
    meta = json.loads(src_meta.read_text(encoding="utf-8"))
    if meta.get("program") != manager.PROGRAM:
        raise ValueError("Input preview is not the expected test program")
    for path, digest in meta["source_sha256"].items():
        if file_hash(Path(path)) != digest:
            raise ValueError("A source changed since the prior dry run; rebuild rather than mix snapshots")
    with src_csv.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or []) != manager.HEADERS:
            raise ValueError("Unexpected input manager table schema")
        original = list(reader)
    csv_targets = exact_csv_targets(args.presi_vf_csv, "WW46")
    vf = manager.read_vf_model(manager.MODEL)
    rows, provenance = convert_rows(original, csv_targets, vf)
    dest = args.output_dir
    paths = [dest / "tracking_visual_review.html", dest / "tracking_visual_review.csv", dest / "tracking_visual_review_metadata.json"]
    if any(p.exists() for p in paths):
        raise FileExistsError("Output already exists; choose a fresh review directory")
    dest.mkdir(parents=True, exist_ok=True)
    with paths[1].open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=HEADERS)
        writer.writeheader()
        writer.writerows(rows)
    result_meta = {"program": manager.PROGRAM, "model_id": "WW46", "model_workbook": str(manager.MODEL),
                   "compatible_vf_csv": str(args.presi_vf_csv) if args.presi_vf_csv else None,
                   "older_csv_not_used": str(LEGACY_CSV), "older_csv_model_id": "WW39",
                   "target_resolution": "compatible CSV exact, then WW46 workbook exact, then existing in-range interpolation; no extrapolation",
                   "target_sources": dict(Counter(p["target_source"] for p in provenance)), "target_provenance": provenance,
                   "threshold": "visual relative gap >10% or <-10%; not an approved pass/fail criterion",
                   "cdyn_comparison": "tester-reference operating condition and units require verification against V1 model",
                   "owner_editing": "not implemented in static preview or live site; planned owner-only server persistence",
                   "source_preview_sha256": file_hash(src_csv), "source_metadata_sha256": file_hash(src_meta),
                   "input_metadata": meta}
    if args.presi_vf_csv:
        result_meta["compatible_vf_csv_sha256"] = file_hash(args.presi_vf_csv)
    paths[2].write_text(json.dumps(result_meta, indent=2, ensure_ascii=False), encoding="utf-8")
    paths[0].write_text(render_html(rows, provenance, result_meta), encoding="utf-8")
    print(json.dumps({"outputs": [str(p) for p in paths], "rows": len(rows), "target_sources": result_meta["target_sources"]}, indent=2))


if __name__ == "__main__":
    main()
