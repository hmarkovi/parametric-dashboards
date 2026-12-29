import re
import sys
import zipfile
import xml.etree.ElementTree as ET

path = r"R:\Products\NVL\NVL-AX\PreSi models\Copy of NVL_AX_PARAMETRIC_DATA_26WW46.xlsx"
ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
z = zipfile.ZipFile(path)
wb = ET.fromstring(z.read("xl/workbook.xml"))
rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
rid = {r.get("Id"): r.get("Target") for r in rels}
shared = []
for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
    shared.append("".join(t.text or "" for t in si.iter("{%s}t" % ns["m"])))
for s in wb.find("m:sheets", ns):
    name = s.get("name")
    target = rid[s.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")]
    print("SHEET", name, target)
    data = z.read("xl/" + target.lstrip("/").replace("xl/", ""))
    root = ET.fromstring(data)
    for row in root.iter("{%s}row" % ns["m"]):
        for c in row:
            if c.get("t") == "s":
                v = c.find("m:v", ns)
                if v is not None and re.search(r"floor", shared[int(v.text)], re.I):
                    print("  hit", name, c.get("r"), shared[int(v.text)])
