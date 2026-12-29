import sys
import pandas as pd

src, dst = sys.argv[1], sys.argv[2]
first = True
n_in = n_out = 0
for ch in pd.read_csv(src, dtype=str, encoding='utf-8-sig', chunksize=500_000):
    n_in += len(ch)
    c = ch[ch['OPERGROUP'] == '6248_CSM']
    n_out += len(c)
    c.to_csv(dst, mode='w' if first else 'a', header=first, index=False)
    first = False
if first:  # nothing read
    pd.DataFrame().to_csv(dst, index=False)
print(f'{src}: rows in {n_in}, CSM rows kept {n_out}')
