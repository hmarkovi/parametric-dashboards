"""Build 25M0+M1 Classhot cohort manifest + UPS_ITD_MODEL string extract (from existing weekly CSVs).
Preserves all rows (retests included). Raw model strings kept verbatim; a long parse is added with
UNNAMED positional fields (f1..f5) - field semantics are not asserted here.
"""
import re, json, datetime
import pandas as pd

SRC = r'R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final'
OUT = r'R:\Products\NVL\NVL-AX\Analysis\ITM_25M0_25M1\run_20261226'
FILES = {'25M0': 'NVLAX62A0H25M0.csv', '25M1': 'NVLAX62A0H25M1.csv'}
ITD_PREFIX = 'DS-IN-NA-GSDS_D_S::UPS_ITD_MODEL_CLASSHOT_'

frames = []
for tag, fn in FILES.items():
    f = f'{SRC}\\{fn}'
    hdr = pd.read_csv(f, nrows=0, encoding='utf-8-sig').columns
    keep = [c for c in hdr if c in ('VISUAL_ID', 'LOTFROMFS') or 'ITD' in c
            or re.match(r'(Lot|Operation|Program Name|LOTS End Date Time|LOTS End WW|LATO Start WW)_', c)]
    df = pd.read_csv(f, usecols=keep, dtype=str, encoding='utf-8-sig')
    df.insert(0, 'COHORT', tag)
    df.insert(1, 'SRC_FILE', fn)
    df.insert(2, 'SRC_ROW', range(2, len(df) + 2))  # 1-based file line incl. header
    frames.append(df)
man = pd.concat(frames, ignore_index=True)

# duplicate/retest flags
man['VID_ROWS_IN_COHORT'] = man.groupby('VISUAL_ID')['VISUAL_ID'].transform('size')
man['VID_IN_BOTH_COHORTS'] = man.groupby('VISUAL_ID')['COHORT'].transform('nunique') > 1
man['VID_LOT_ROWS'] = man.groupby(['VISUAL_ID', 'Lot_CLASSHOT'])['VISUAL_ID'].transform('size')

orig_col = ITD_PREFIX + 'Original'
man['ITD_ORIGINAL_PRESENT'] = man[orig_col].notna() & (man[orig_col].str.strip() != '')
for sf in ('CSM', 'PHMCOLD', 'PHMHOT', 'PHMROOM'):
    man[f'HAS_6248_{sf}'] = man[f'Lot_6248_{sf}'].notna()

man.to_csv(f'{OUT}\\cohort\\cohort_manifest_classhot_25M0_25M1.csv', index=False, encoding='utf-8-sig')

# unit list for downstream pulls (distinct VID + Lot_CLASSHOT)
units = (man[['COHORT', 'VISUAL_ID', 'Lot_CLASSHOT', 'Program Name_CLASSHOT', 'Operation_CLASSHOT']]
         .drop_duplicates())
units.to_csv(f'{OUT}\\cohort\\cohort_units_vid_lot.csv', index=False, encoding='utf-8-sig')
pd.Series(sorted(man['VISUAL_ID'].dropna().unique())).to_csv(
    f'{OUT}\\cohort\\cohort_visual_ids.txt', index=False, header=False)
pd.Series(sorted(man['Lot_CLASSHOT'].dropna().unique())).to_csv(
    f'{OUT}\\cohort\\cohort_lots_classhot.txt', index=False, header=False)

# AQUA model string extract (wide, verbatim)
itd_cols = [c for c in man.columns if c.startswith(ITD_PREFIX)]
base = ['COHORT', 'SRC_FILE', 'SRC_ROW', 'VISUAL_ID', 'Lot_CLASSHOT', 'Program Name_CLASSHOT',
        'Operation_CLASSHOT', 'LOTS End Date Time_CLASSHOT']
base = [c for c in base if c in man.columns]
man[base + itd_cols].to_csv(f'{OUT}\\classhot_model\\aqua_UPS_ITD_MODEL_strings_wide.csv',
                            index=False, encoding='utf-8-sig')

# long parse of the Original string: DOMAIN:seg%seg_DOMAIN:seg...  seg = a^b^c^d^bool (unnamed fields)
rows = []
for r in man[base + [orig_col]].itertuples(index=False):
    s = r[-1]
    if not isinstance(s, str) or not s.strip():
        continue
    for dom_blk in s.split('_'):
        if ':' not in dom_blk:
            rows.append((*r[:-1], dom_blk, None, None, None, None, None, None, None))
            continue
        dom, segs = dom_blk.split(':', 1)
        for i, seg in enumerate(segs.split('%')):
            f = seg.split('^')
            f += [None] * (5 - len(f))
            rows.append((*r[:-1], dom, i, seg, *f[:5]))
long_cols = base + ['DOMAIN', 'SEG_IDX', 'SEG_RAW', 'f1', 'f2', 'f3', 'f4', 'f5']
pd.DataFrame(rows, columns=long_cols).to_csv(
    f'{OUT}\\classhot_model\\aqua_UPS_ITD_MODEL_original_parsed_long.csv', index=False, encoding='utf-8-sig')

summary = {
    'built': datetime.datetime.now().isoformat(timespec='seconds'),
    'rows': int(len(man)),
    'rows_by_cohort': man.COHORT.value_counts().to_dict(),
    'unique_vid_by_cohort': man.groupby('COHORT').VISUAL_ID.nunique().to_dict(),
    'unique_vid_total': int(man.VISUAL_ID.nunique()),
    'vids_in_both_cohorts': int(man.loc[man.VID_IN_BOTH_COHORTS, 'VISUAL_ID'].nunique()),
    'vids_with_multiple_rows': int(man.loc[man.VID_ROWS_IN_COHORT > 1, 'VISUAL_ID'].nunique()),
    'unique_lots_classhot': int(man.Lot_CLASSHOT.nunique()),
    'itd_original_present': int(man.ITD_ORIGINAL_PRESENT.sum()),
    'itd_columns': itd_cols,
    'programs_classhot': man['Program Name_CLASSHOT'].value_counts().to_dict(),
    'operations_classhot': man['Operation_CLASSHOT'].value_counts().to_dict(),
    'rows_with_6248_cold_like_subflows': {sf: int(man[f'HAS_6248_{sf}'].sum()) for sf in ('CSM', 'PHMCOLD', 'PHMHOT', 'PHMROOM')},
}
json.dump(summary, open(f'{OUT}\\cohort\\cohort_summary.json', 'w'), indent=2)
print(json.dumps(summary, indent=2))
