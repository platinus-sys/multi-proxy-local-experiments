#!/usr/bin/env python3
"""Embed the report's local PNG relationships in an existing DOCX export."""
from pathlib import Path
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(__file__).resolve().parents[2]
report = root / 'results/part2/20261120T155321Z_33053/report.docx'
temp = report.with_suffix('.embedded.tmp')
rel_ns = 'http://schemas.openxmlformats.org/package/2006/relationships'
types_ns = 'http://schemas.openxmlformats.org/package/2006/content-types'
ET.register_namespace('', rel_ns)
with ZipFile(report) as src:
    items = {item.filename: src.read(item.filename) for item in src.infolist()}
rels = ET.fromstring(items['word/_rels/document.xml.rels'])
images = {}
for rel in rels:
    if rel.get('Type', '').endswith('/image') and rel.get('TargetMode') == 'External':
        url = urlparse(rel.attrib['Target'])
        if url.scheme != 'file':
            raise ValueError(f'Unexpected image URL: {url.geturl()}')
        path = Path(unquote(url.path)).resolve()
        if path.parent != (report.parent / 'figures').resolve() or path.suffix != '.png':
            raise ValueError(f'Unexpected image path: {path}')
        target = f'media/{path.name}'
        images['word/' + target] = path.read_bytes()
        rel.set('Target', target)
        del rel.attrib['TargetMode']
if len(images) != 6:
    raise ValueError(f'Expected six images, got {len(images)}')
items['word/_rels/document.xml.rels'] = ET.tostring(rels, encoding='utf-8', xml_declaration=True)
types = ET.fromstring(items['[Content_Types].xml'])
if not any(el.get('Extension') == 'png' for el in types):
    ET.SubElement(types, f'{{{types_ns}}}Default', {'Extension': 'png', 'ContentType': 'image/png'})
ET.register_namespace('', types_ns)
items['[Content_Types].xml'] = ET.tostring(types, encoding='utf-8', xml_declaration=True)
items.update(images)
with ZipFile(temp, 'w', ZIP_DEFLATED) as dest:
    for name, data in items.items():
        dest.writestr(name, data)
temp.replace(report)
print(f'Embedded {len(images)} images in {report}')
