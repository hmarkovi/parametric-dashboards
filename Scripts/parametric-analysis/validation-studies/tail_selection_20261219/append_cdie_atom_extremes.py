from __future__ import annotations

from pathlib import Path

import pandas as pd
from bs4 import BeautifulSoup

ROOT = Path(r'R:\Products\NVL\NVL-AX\Analysis')
SOURCE_REPORT = ROOT / 'Unit selection PVT 20261219' / '20261219_highest_parameter_unit_selection.html'
DEST_REPORT = ROOT / 'Unit selection PVT 20261215' / '20261220_NVLAx_highest_domain_parameter_unit_selection.html'
DATA = ROOT / 'Unit selection PVT 20261219' / '20261219_highest_parameter_unit_selection_all_selected_units.csv'
ORIGINAL_VIDS = {
    'D67N6M6900263', 'D69G2R6500135', 'D67N6M6900100', 'D67N6M6900019', 'D61U0B6400086',
    'D69G2R6500307', 'D68X6N1400296', 'D6UQ084200343', 'D6XQ432200273', 'D6UQ084200589',
    'D6F398E300256', 'D6UQ084200092', 'D6A43C1700279', 'D6UQ084200612', 'D67N6M6900091',
}
METRICS = [
    ('Atom', 'SICC', 'sicc'), ('Atom', 'VMIN', 'vmin'), ('Atom', 'DTS', 'dts'), ('Atom', 'UPM', 'upm'),
    ('SA-Atom', 'SICC', 'sicc'), ('SA-Atom', 'VMIN', 'vmin'), ('SA-Atom', 'DTS', 'dts'), ('SA-Atom', 'UPM', 'upm'),
    ('Core', 'SICC', 'sicc'), ('Core', 'VMIN', 'vmin'), ('Core', 'DTS', 'dts'),
    ('GT', 'SICC', 'sicc'), ('GT', 'VMIN', 'vmin'), ('GT', 'DTS', 'dts'), ('GT', 'UPM', 'upm'),
    ('NPU', 'SICC', 'sicc'), ('NPU', 'VMIN', 'vmin'), ('NPU', 'DTS', 'dts'),
    ('SAQ', 'SICC', 'sicc'), ('SAQ', 'VMIN', 'vmin'), ('SAQ', 'DTS', 'dts'),
]


def format_value(value: float, kind: str) -> str:
    if pd.isna(value):
        return '-'
    if kind == 'vmin':
        return f'{value:.4f}'
    if kind == 'dts':
        return f'{value:.1f}'
    return f'{value:.4g}'


def main() -> None:
    df = pd.read_csv(DATA)
    selected = df[~df.VISUAL_ID.isin(ORIGINAL_VIDS)].copy()
    extras = selected.sort_values(
        ['Atom_VMIN_pctile', 'Atom_VMIN', 'VISUAL_ID'], ascending=[False, False, True]
    ).head(5)
    if len(extras) != 5 or extras.VISUAL_ID.isin(ORIGINAL_VIDS).any():
        raise RuntimeError('Could not identify five distinct additional candidates.')

    report_text = DEST_REPORT.read_text(encoding='utf-8')
    soup = BeautifulSoup(report_text, 'html.parser')
    main_table = next(
        table for table in soup.find_all('table')
        if any(th.get_text(' ', strip=True) == 'Visual ID' for th in table.find_all('th'))
    )
    tbody = main_table.find('tbody')
    if tbody is None:
        raise RuntimeError('The selection table has no tbody.')
    if soup.find(id='added-cdie-atom-extremes'):
        raise RuntimeError('The additional Atom rows are already present; refusing to duplicate them.')

    separator = soup.new_tag('tr', attrs={'class': 'sep added-atom-separator', 'id': 'added-cdie-atom-extremes'})
    label = soup.new_tag('td', colspan=str(5 + len(METRICS)))
    label.string = 'ADDED — 5 ADDITIONAL CDIE ATOM EXTREMES (ranked by Atom Vmin; appended 2026-12-20)'
    separator.append(label)
    tbody.append(separator)

    template = next(row for row in tbody.find_all('tr') if row.find('td') and len(row.find_all('td')) == 5 + len(METRICS))
    for _, record in extras.iterrows():
        row = BeautifulSoup(str(template), 'html.parser').find('tr')
        row['class'] = list(dict.fromkeys(row.get('class', []) + ['added-atom-extreme']))
        cells = row.find_all('td', recursive=False)
        cells[0].clear()
        cells[0].append(soup.new_tag('b'))
        cells[0].b.string = str(record.VISUAL_ID)
        cells[1].clear()
        cells[1].string = 'ADDED — CDIE Atom extreme'
        cells[2].clear()
        cells[2].string = str(record.Program)
        cells[3].clear()
        cells[3].string = '—'
        cells[4].clear()
        cells[4].string = f"Added: Atom Vmin P{record.Atom_VMIN_pctile:.2f}"

        for index, (domain, upper, kind) in enumerate(METRICS, start=5):
            value = record.get(f'{domain}_{upper}')
            percentile = record.get(f'{domain}_{upper}_pctile')
            cell = cells[index]
            cell.clear()
            cell.attrs.pop('class', None)
            if pd.isna(value):
                cell.string = '-'
                continue
            cell.append(soup.new_string(format_value(float(value), kind)))
            if pd.notna(percentile):
                marker = soup.new_tag('span', attrs={'class': 'pc'})
                marker.string = f'P{percentile:.0f}'
                cell.append(marker)
                if percentile >= 97.5:
                    cell['class'] = ['p3']
                elif percentile >= 90:
                    cell['class'] = ['p2']
        tbody.append(row)

    style = soup.new_tag('style')
    style.string = '.added-atom-separator td{background:#d8e8f7!important;border-top:3px solid #205b87}.added-atom-extreme td{background:#eef6ff;border-top:2px solid #8bb5da}.added-atom-extreme td:first-child{font-weight:bold}'
    soup.head.append(style)
    updated = str(soup)

    # Keep both the user's requested copy and the source report synchronized.
    DEST_REPORT.write_text(updated, encoding='utf-8')
    SOURCE_REPORT.write_text(updated, encoding='utf-8')
    print('ADDED_UNITS:')
    print(extras[['VISUAL_ID', 'Lot', 'Atom_VMIN', 'Atom_VMIN_pctile']].to_string(index=False))
    print(f'REPORT: {DEST_REPORT}')
    print(f'BYTES: {DEST_REPORT.stat().st_size}')


if __name__ == '__main__':
    main()
