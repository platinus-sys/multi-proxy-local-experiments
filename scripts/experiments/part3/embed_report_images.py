#!/usr/bin/env python3
"""Embed LibreOffice's externally linked PNGs and fit them onto an A4 page."""
from pathlib import Path
import re
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parents[2]
path = root / 'results/part3/report.docx'
tmp = path.with_suffix('.tmp')
with ZipFile(path) as src:
    data = {i.filename: src.read(i.filename) for i in src.infolist()}
ns = 'http://schemas.openxmlformats.org/package/2006/relationships'
typens = 'http://schemas.openxmlformats.org/package/2006/content-types'
rels = ET.fromstring(data['word/_rels/document.xml.rels'])
image_ids = set()
for rel in rels:
    if not (rel.get('Type', '').endswith('/image') and rel.get('TargetMode') == 'External'):
        continue
    url = urlparse(rel.attrib['Target'])
    p = Path(unquote(url.path)).resolve()
    if url.scheme != 'file' or not p.is_relative_to((root / 'results/part3').resolve()) or p.suffix != '.png':
        raise ValueError(f'Unexpected image: {url.geturl()}')
    name = rel.attrib['Id'] + '_' + p.name
    dest = 'word/media/' + name
    if dest in data:
        raise ValueError(f'Duplicate image: {name}')
    data[dest] = p.read_bytes()
    image_ids.add(rel.attrib['Id'])
    rel.set('Target', 'media/' + name)
    del rel.attrib['TargetMode']
if len(image_ids) != 5:
    raise ValueError(f'Expected five image relationships, got {len(image_ids)}')
ET.register_namespace('', ns)
data['word/_rels/document.xml.rels'] = ET.tostring(rels, encoding='utf-8', xml_declaration=True)
types = ET.fromstring(data['[Content_Types].xml'])
if not any(el.get('Extension') == 'png' for el in types):
    ET.SubElement(types, f'{{{typens}}}Default', {'Extension': 'png', 'ContentType': 'image/png'})
ET.register_namespace('', typens)
data['[Content_Types].xml'] = ET.tostring(types, encoding='utf-8', xml_declaration=True)
doc = data['word/document.xml'].decode('utf-8')
for image_id in image_ids:
    doc, count = re.subn(r'r:link="' + re.escape(image_id) + '"', f'r:embed="{image_id}"', doc)
    if count != 1:
        raise ValueError(f'Expected one image reference for {image_id}, got {count}')


def resize(match):
    block = match.group()
    if not any(f'r:embed="{image_id}"' in block for image_id in image_ids):
        return block
    ext = re.search(r'<wp:extent cx="(\d+)" cy="(\d+)"', block)
    if not ext:
        raise ValueError('Image lacks extent')
    x, y = map(int, ext.groups())
    scale = min(1., 5.8 * 914400 / x, 4.4 * 914400 / y)
    x2, y2 = round(x * scale), round(y * scale)
    old, new = f'cx="{x}" cy="{y}"', f'cx="{x2}" cy="{y2}"'
    if block.count(old) != 2:
        raise ValueError(f'Unexpected image size occurrences: {block.count(old)}')
    return block.replace(old, new)


doc = re.sub(r'<wp:inline\b.*?</wp:inline>', resize, doc, flags=re.S)
data['word/document.xml'] = doc.encode('utf-8')
with ZipFile(tmp, 'w', ZIP_DEFLATED) as out:
    for name, content in data.items():
        out.writestr(name, content)
tmp.replace(path)
print(f'Embedded and resized {len(image_ids)} images in {path}')
