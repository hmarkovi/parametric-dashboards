#!/usr/bin/env python3
"""Minimal stdlib reader for Outlook .msg (OLE compound file).

Dumps the stream list, the HTML/plain body and every attachment to an output
folder. No third-party packages.

  python msg_extract.py "<file.msg>" -o <out_dir>
"""

import argparse
import struct
import sys
from pathlib import Path

ENDOFCHAIN = 0xFFFFFFFE
FREESECT = 0xFFFFFFFF


class CFB:
    def __init__(self, data):
        self.d = data
        if data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            raise ValueError("not an OLE compound file")
        (self.sec_shift, self.mini_shift) = struct.unpack_from("<HH", data, 0x1E)
        self.sec = 1 << self.sec_shift
        self.mini = 1 << self.mini_shift
        (n_fat, dir_start, _, self.cutoff, mini_start, n_mini, difat_start, n_difat) = struct.unpack_from(
            "<IIIIIIII", data, 0x2C)
        difat = list(struct.unpack_from("<109I", data, 0x4C))
        s = difat_start
        for _ in range(n_difat):
            if s in (ENDOFCHAIN, FREESECT):
                break
            sec = self._sector(s)
            vals = struct.unpack("<%dI" % (self.sec // 4), sec)
            difat.extend(vals[:-1])
            s = vals[-1]
        self.fat = []
        for s in difat[:n_fat]:
            if s == FREESECT:
                continue
            self.fat.extend(struct.unpack("<%dI" % (self.sec // 4), self._sector(s)))
        dir_data = self._chain(dir_start)
        self.entries = []
        for i in range(len(dir_data) // 128):
            e = dir_data[i * 128:(i + 1) * 128]
            nlen = struct.unpack_from("<H", e, 64)[0]
            name = e[:max(nlen - 2, 0)].decode("utf-16-le", "replace")
            typ = e[66]
            left, right, child = struct.unpack_from("<III", e, 68)
            start = struct.unpack_from("<I", e, 116)[0]
            size = struct.unpack_from("<Q", e, 120)[0]
            self.entries.append(dict(id=i, name=name, type=typ, left=left, right=right,
                                     child=child, start=start, size=size))
        self.root = self.entries[0]
        self.minifat = []
        if mini_start not in (ENDOFCHAIN, FREESECT):
            mf = self._chain(mini_start)
            self.minifat = list(struct.unpack("<%dI" % (len(mf) // 4), mf))
        self.ministream = self._chain(self.root["start"])[:self.root["size"]]

    def _sector(self, n):
        off = (n + 1) * self.sec
        return self.d[off:off + self.sec]

    def _chain(self, start):
        out = []
        s, seen = start, set()
        while s not in (ENDOFCHAIN, FREESECT) and s not in seen and s < len(self.fat):
            seen.add(s)
            out.append(self._sector(s))
            s = self.fat[s]
        return b"".join(out)

    def _mini_chain(self, start):
        out = []
        s, seen = start, set()
        while s not in (ENDOFCHAIN, FREESECT) and s not in seen and s < len(self.minifat):
            seen.add(s)
            out.append(self.ministream[s * self.mini:(s + 1) * self.mini])
            s = self.minifat[s]
        return b"".join(out)

    def read(self, entry):
        if entry["size"] < self.cutoff:
            return self._mini_chain(entry["start"])[:entry["size"]]
        return self._chain(entry["start"])[:entry["size"]]

    def children(self, entry):
        out = []

        def walk(i):
            if i == FREESECT or i >= len(self.entries):
                return
            e = self.entries[i]
            walk(e["left"])
            out.append(e)
            walk(e["right"])

        walk(entry["child"])
        return out


def prop_string(cfb, storage, prefix):
    for e in cfb.children(storage):
        if e["type"] == 2 and e["name"].upper().startswith("__SUBSTG1.0_" + prefix):
            raw = cfb.read(e)
            if e["name"].upper().endswith("001F"):
                return raw.decode("utf-16-le", "replace")
            return raw.decode("cp1252", "replace")
    return None


def prop_bytes(cfb, storage, prefix):
    for e in cfb.children(storage):
        if e["type"] == 2 and e["name"].upper().startswith("__SUBSTG1.0_" + prefix):
            return cfb.read(e)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("msg")
    ap.add_argument("-o", "--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cfb = CFB(Path(a.msg).read_bytes())
    root = cfb.root
    print("Top-level entries:")
    for e in cfb.children(root):
        print(f"  [{e['type']}] {e['name']}  ({e['size']} bytes)")
    subj = prop_string(cfb, root, "0037")
    print("Subject:", subj)
    html_b = prop_bytes(cfb, root, "10130102")
    if html_b:
        (out / "body.html").write_bytes(html_b)
        print("body.html:", len(html_b), "bytes")
    body = prop_string(cfb, root, "1000")
    if body:
        (out / "body.txt").write_text(body, encoding="utf-8")
        print("body.txt:", len(body), "chars")
    n = 0
    for e in cfb.children(root):
        if e["type"] == 1 and e["name"].startswith("__attach_version1.0_"):
            fname = prop_string(cfb, e, "3707") or prop_string(cfb, e, "3704") or f"attach_{n}"
            data = prop_bytes(cfb, e, "37010102")
            if data is None:
                # embedded message or object
                print(f"  attachment {fname}: no binary data (embedded?)")
                continue
            safe = "".join(c if c not in '<>:"/\\|?*' else "_" for c in fname)
            (out / safe).write_bytes(data)
            print(f"  attachment: {safe} ({len(data)} bytes)")
            n += 1
    print(f"{n} attachments written to {out}")


if __name__ == "__main__":
    sys.exit(main())
