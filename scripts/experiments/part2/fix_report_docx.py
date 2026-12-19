#!/usr/bin/env python3
"""Fix embedded-image references and page-sized dimensions in the report."""
from pathlib import Path
import re
from zipfile import ZipFile, ZIP_DEFLATED

path = Path(__file__).resolve().parents[2] / 'results/part2/20261120T155321Z_33053/report.docx'
temp = path.with_suffix('.fixed.tmp')
with ZipFile(path) as src:
    entries = {item.filename: src.read(item.filename) for item in src.infolist()}
doc = entries['word/document.xml'].decode('utf-8')
doc, links = re.subn(r'r:link="(rId(?:6|7|8|9|10|11))"', r'r:embed="\1"', doc)
if links != 6:
    raise ValueError(f'Expected six image references, found {links}')
doc, dims = re.subn(r'cx="13716000" cy="10668000"', 'cx="5394960" cy="4196080"', doc)
if dims != 12:
    raise ValueError(f'Expected 12 dimensions, found {dims}')
entries['word/document.xml'] = doc.encode('utf-8')
with ZipFile(temp, 'w', ZIP_DEFLATED) as out:
    for name, content in entries.items():
        out.writestr(name, content)
temp.replace(path)
print(f'Fixed {links} images and {dims} extents')
