import importlib.util
from pathlib import Path
import pandas as pd

base = Path(r'C:\Users\hmarkovi\Downloads\parametric-dashboards\unit-selection\tail-units\build_tail_unit_selection.py')
spec = importlib.util.spec_from_file_location('base', base)
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)
root = Path(r'R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final')
stats = pd.read_csv(r'R:\Products\NVL\NVL-AX\Analysis\Unit selection PVT 20261219\20261219_joint_tail_unit_selection_population_stats.csv')
print('GT thresholds:', stats[(stats.Domain == 'GT') & stats.Parameter.isin(['vmin', 'dts'])][['Parameter', 'p90']].to_string(index=False))
for file in ('NVLAX62A0H25M0.csv', 'NVLAX62A0H25M1.csv'):
    data = b.build_metrics(root / file)
    rows = data[data.VID == 'D6XQ432200273']
    print(rows[['VID', 'Lot', 'Prog', 'GT|vmin|2.200', 'GT|dts|2.200']].to_string(index=False))
