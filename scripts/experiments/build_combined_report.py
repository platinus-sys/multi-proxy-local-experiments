#!/usr/bin/env python3
"""Build the short submission report from measured results and saved figures."""
import csv
from html import escape
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUTDIR = ROOT / 'results/combined_report'
COMPARISON = ROOT / 'results/part2/comparison_final'
PART3 = ROOT / 'results/part3'
BASENAME = 'Multi_Proxy_report_final'
REPO = 'https://github.com/platinus-sys/multi-proxy-experiments'


def image(path):
    if not path.is_file():
        raise FileNotFoundError(path)
    return f'<p><img src="{escape(path.as_uri(), quote=True)}"></p>'


def table(headers, rows):
    heading = ''.join(f'<th>{escape(str(text))}</th>' for text in headers)
    body = ''.join('<tr>' + ''.join(f'<td>{escape(str(text))}</td>' for text in row) + '</tr>' for row in rows)
    return f'<table><tr>{heading}</tr>{body}</table>'


def decimal(value, digits):
    return f'{float(value):.{digits}f}'.replace('.', ',')


modes = {'baseline': 'Без помех', 'delay': 'Задержка 100 мс', 'loss': 'Потери 1%'}
with (COMPARISON / 'comparison_by_mode.csv').open(newline='') as f:
    stats = {(r['mode'], r['metric']): r for r in csv.DictReader(f)}
columns = (
    ('ate_rmse_combined_m', 3), ('netem_gb', 2), ('payload_mb', 1),
    ('sum_iteration_wall_s', 0), ('play_to_saved_wall_seconds', 1),
)
results = []
for mode, label in modes.items():
    row = [label]
    for metric, digits in columns:
        values = stats[mode, metric]
        if values['observations'] != '3':
            raise ValueError(f'Expected three measurements for {mode} / {metric}')
        row.append(f"{decimal(values['mean'], digits)} ± {decimal(values['sample_sd'], digits)}")
    results.append(row)

report = f'''<h1>Multi-Proxy на S3E College</h1>
<h2>1. Совместная карта трёх роботов</h2>
<p><b>Данные.</b> Полная запись S3E College, 877,626 с, время bag 1747991494,43–1747992372,05. Входная одометрия Co-LRIO — последовательность оценок позы каждого робота. Взяли её из подготовленной записи вместе с облаками, как предусмотрено Multi-Proxy. Один и тот же вход позволяет сравнить влияние межроботного обмена при неизменном фронтенде.</p>
<p><b>Топики и координаты.</b> Для робота N одометрия приходит в <code>/robot_N/mapping/odometry</code> в системе <code>robot_N/odom</code>, облака — в <code>/robot_N/deskew/cloud_deskewed</code> в системе <code>robot_N/lidar_link</code>. Пары сопоставляются по меткам времени с допуском 1 мкс. Карты и траектории экспортируются в общую опорную систему прохода.</p>
<p><b>Подготовка входа.</b> Взяли готовые облака с компенсацией движения и соответствующие им оценки поз Co-LRIO. Полный bag воспроизводили в исходном порядке; на всех прогонах использовали одну и ту же запись.</p>
<p><b>Идея метода.</b> Роботы строят локальные карты, ищут общие места по дескрипторам, проверяют совпадения по геометрии и совместно уточняют взаимное положение карт. Межроботное замыкание связывает два наблюдения одного места разными роботами.</p>
<table style="width:100%;border:0" cellpadding="3">
<tr><td style="border:0"><b>Общее облако точек</b></td><td style="border:0"><b>Замыкания петель</b></td></tr>
<tr><td style="border:0">{image(ROOT / 'result_data/part1/Screenshot from 2026-11-20 16-59-00.png')}</td>
<td style="border:0">{image(ROOT / 'result_data/part1/Screenshot from 2026-11-20 16-58-13.png')}</td></tr>
</table>
<p>RViz показывает общую карту и принятые замыкания жёлтыми линиями. Слой включает внутри- и межроботные рёбра. Пример межроботной пары с геометрической проверкой — кадры 10232 робота 1 и 155 робота 0. Траектории всех трёх роботов показаны на картах в §2.</p><p><b>Видео RViz (60 с)</b><br><a href="https://drive.google.com/file/d/1kIdJ6X2Y_nk7xy1zE2rRo24Ge4mVl0td/view">https://drive.google.com/file/d/1kIdJ6X2Y_nk7xy1zE2rRo24Ge4mVl0td/view</a></p>

<h2 class="newpage">2. Влияние качества связи</h2>
<p><b>Эксперимент.</b> Девять прогонов одной записи на скорости 1×, по три на режим. Через <a href="{REPO}/blob/041b099/src/part2/network.sh"><code>tc netem</code></a> для трафика между адресами контейнеров задали штатную связь, задержку 100 мс на отправителе или случайный сброс 1% пакетов. Время ожидания после записи одинаковое — 120 с.</p>
<p><b>Зачем эти метрики.</b> ATE RMSE измеряет ошибку позиций относительно RTK и сильнее учитывает крупные отклонения. Позиции из TUM сопоставили с ближайшими метками RTK в пределах 0,55 с, пропуски исключили. Перед расчётом применили одно общее жёсткое SE(3)-выравнивание на прогон. Трафик <code>tc</code> показывает нагрузку сети, включая часть входных и служебных данных. Объём учтённых публикаций характеризует обмен приложения. Сумма длительностей итераций показывает нагрузку оптимизатора по трём параллельным потокам. Время до сохранения показывает длительность всего измеряемого прохода, включая ожидание и выгрузку.</p>
{table(('Режим', 'ATE, м', 'Трафик, ГБ', 'Публикации, МБ', 'Оптимизатор, с', 'До записи, с'), results)}
<p>Среднее ± выборочное стандартное отклонение. Воспроизведение во всех режимах заняло около 879 с. При потерях очередь отбросила в среднем около 10,3 тыс. пакетов за прогон. <a href="{REPO}/blob/041b099/data/comparison_per_run.csv">Замеры по прогонам</a> · <a href="{REPO}/blob/041b099/data/comparison_by_mode.csv">Сводка по режимам</a>.</p>
<p><b>Вывод.</b> Во всех проверенных режимах получены совместные карты. При задержке средняя длительность работы оптимизатора выросла на 24%, с заметным разбросом. По этим повторам меньшая ATE при помехах не устанавливает преимущества. Метод применим при таких задержках и потерях, когда роботы видят общие места. Для жёсткого ограничения задержки обработки нужен замер на целевой сети.</p>
<p>Ниже для каждого режима показаны карта с траекториями из первого прогона и один и тот же участок перекрытия 40 × 40 м. Цвета роботов одинаковы во всех панелях.</p>
'''
for mode, title in modes.items():
    report += f'<h3 class="newpage">2. {title} — карта и участок перекрытия</h3>'
    for kind in ('overview', 'zoom'):
        report += image(COMPARISON / 'figures' / f'{mode}_{kind}.png')

report += f'''
<h2 class="newpage">3. Вклад совместной оптимизации</h2>
<p><b>Эксперимент.</b> Сравнили вход Co-LRIO, <a href="{REPO}/blob/041b099/src/part3/run_isolated.sh">локальную обработку Multi-Proxy без обнаружения соседей</a> и совместную обработку. Во всех вариантах дали одинаковые облака и одометрию. Привязку к RTK оценили по первым 100 с и зафиксировали. Для локальных карт она задаёт начальное взаимное положение. ATE посчитали по 1063 общим позициям за пределами этого окна.</p>
{table(('ATE RMSE, м', 'Робот 0', 'Робот 1', 'Робот 2', 'Все'), (
    ('Вход Co-LRIO', '5,83', '9,71', '3,40', '7,18'),
    ('Без связи', '5,33', '4,82', '3,83', '4,69'),
    ('Совместно', '7,58', '4,19', '3,50', '5,21'),
))}
<p>ATE показывает абсолютную точность относительно RTK. Для <a href="{REPO}/blob/041b099/src/part3/analyze_comparison.py">сравнения карт</a> обрезали PCD до участка 40 × 40 м и проредили точки с шагом вокселя 0,5 м. Затем измерили расстояние от каждой оставшейся точки одной карты до ближайшей 3D-точки другой. Медиана показывает типичный зазор, P90 — величину крупных зазоров, характерных для раздвоенных контуров.</p>
{table(('Пара', 'Без связи, медиана / P90, м', 'Совместно, медиана / P90, м'), (
    ('0 → 1', '3,17 / 5,60', '0,52 / 1,42'),
    ('0 → 2', '0,83 / 1,63', '0,62 / 1,46'),
    ('1 → 2', '3,16 / 6,05', '0,60 / 1,29'),
))}
{image(PART3 / '20261121T180646Z_60785/comparison/surface_overlap.png')}
<p>Участок перекрытия после локальной и совместной обработки. У совместной карты контуры ближе, особенно для пар с роботом 1.</p>

<h3 class="newpage">3. Временный обрыв и вывод</h3>
<p>С 400-й по 520-ю секунду <a href="{REPO}/blob/041b099/src/part3/run_interruption.sh">блокировали межроботные данные</a>. Входная одометрия и обнаружение соседей продолжали работать. После восстановления первые сообщения всех четырёх типов прошли примерно за 1 с. Эта метрика показывает, когда возобновился обмен. Ключевые кадры продолжали уточняться и после восстановления.</p>
{image(PART3 / '20261121T185919Z_81260/interruption/run_1/outage_counts.png')}
<p>Итоговые медианы расстояний для пар 0→1, 0→2, 1→2 после обрыва — 0,53 / 0,61 / 0,58 м. При непрерывной связи — 0,52 / 0,62 / 0,60 м. Они показывают, насколько близким осталось согласование карт после обрыва.</p>
<p><b>Вывод.</b> Совместная обработка заметно сблизила поверхности. Абсолютная ATE снизилась у двух роботов из трёх относительно локальной обработки, а общая выросла с 4,69 до 5,21 м. Метод стоит применять для общей карты при достаточном перекрытии и временных сбоях связи. Для задач с требованиями к абсолютным координатам нужна внешняя проверка. Точность входной одометрии в этом опыте специально не меняли, поэтому устойчивость к её ухудшению ещё предстоит измерить.</p>

<h2>Воспроизведение и границы выводов</h2>
<p>Intel Core Ultra 5 125H, 18 логических CPU, 15 ГиБ RAM, Docker и ROS Noetic. Multi-Proxy <code>e9f9e3a</code>, код экспериментов <code>041b099</code>. Обученные веса для запуска Multi-Proxy не требуются. Исходные настройки Co-LRIO для подготовленной записи не опубликованы в материалах эксперимента.</p>
<pre>REPEATS=3 bash <a href="{REPO}/blob/041b099/src/part2/run_timing.sh">src/part2/run_timing.sh</a>
bash <a href="{REPO}/blob/041b099/src/part3/run_isolated.sh">src/part3/run_isolated.sh</a>
bash <a href="{REPO}/blob/041b099/src/part3/run_interruption.sh">src/part3/run_interruption.sh</a></pre>
<p><a href="{REPO}/blob/041b099/docs/reproduction.md">Подготовка стенда и расчёт метрик</a> · <a href="{REPO}/tree/041b099/src">Все скрипты</a>. ATE предварительная: использован RTK S3E Campus Road 1, соответствие роботов установлено по траекториям, привязку антенны к LiDAR нужно подтвердить. Для вывода о влиянии качества одометрии нужен отдельный опыт с контролируемым дрейфом. Для оценки обрыва в других условиях нужны повторы.</p>
'''

document = '''<!doctype html><html lang="ru"><head><meta charset="utf-8">
<title>Multi-Proxy на S3E College</title><style>
body{font-family:Arial,sans-serif;font-size:10.5pt;color:#172335}
h1,h2,h3{color:#17385c}.newpage{page-break-before:always}
table{border-collapse:collapse;width:100%}td,th{border:1px solid #aab;padding:4px}
th{background:#e8eef5}pre{font-size:9pt}
</style></head><body>''' + report + '</body></html>'

OUTDIR.mkdir(parents=True, exist_ok=True)
with TemporaryDirectory(dir=OUTDIR) as work:
    html = Path(work) / f'{BASENAME}.html'
    html.write_text(document, encoding='utf-8')
    subprocess.run(['libreoffice', '-env:UserInstallation=file:///tmp/multi_proxy_combined_lo',
                    '--headless', '--convert-to', 'docx:Office Open XML Text',
                    '--outdir', work, str(html)], check=True)
    DOCX = Path(work) / f'{BASENAME}.docx'
    # Embed the images before replacing the published report.
    # Writer/Web initially produces external image links. Embed them and adjust
    # both extent fields, then render the document to verify in LibreOffice.
    with ZipFile(DOCX) as src:
        data = {i.filename: src.read(i.filename) for i in src.infolist()}
    ns = 'http://schemas.openxmlformats.org/package/2006/relationships'
    typens = 'http://schemas.openxmlformats.org/package/2006/content-types'
    rels = ET.fromstring(data['word/_rels/document.xml.rels'])
    ids = set()
    rviz_ids = set()
    for rel in rels:
        if not (rel.get('Type', '').endswith('/image') and rel.get('TargetMode') == 'External'):
            continue
        url = urlparse(rel.attrib['Target'])
        p = Path(unquote(url.path)).resolve()
        if url.scheme != 'file' or not p.is_relative_to(ROOT) or p.suffix.lower() != '.png':
            raise ValueError(f'Unexpected image relationship: {url.geturl()}')
        name = rel.attrib['Id'] + '_' + p.name
        data['word/media/' + name] = p.read_bytes()
        ids.add(rel.attrib['Id'])
        if p.parent == ROOT / 'result_data/part1':
            rviz_ids.add(rel.attrib['Id'])
        rel.set('Target', 'media/' + name)
        del rel.attrib['TargetMode']
    if len(ids) != 10:
        raise ValueError(f'Expected 10 images, got {len(ids)}')
    ET.register_namespace('', ns)
    data['word/_rels/document.xml.rels'] = ET.tostring(rels, encoding='utf-8', xml_declaration=True)
    types = ET.fromstring(data['[Content_Types].xml'])
    if not any(el.get('Extension') == 'png' for el in types):
        ET.SubElement(types, f'{{{typens}}}Default', {'Extension': 'png', 'ContentType': 'image/png'})
    ET.register_namespace('', typens)
    data['[Content_Types].xml'] = ET.tostring(types, encoding='utf-8', xml_declaration=True)
    doc = data['word/document.xml'].decode('utf-8')
    for image_id in ids:
        doc, count = re.subn(r'r:link="' + re.escape(image_id) + '"', f'r:embed="{image_id}"', doc)
        if count != 1:
            raise ValueError(f'Expected one image link for {image_id}, got {count}')


    def resize(match):
        block = match.group()
        if not any(f'r:embed="{image_id}"' in block for image_id in ids):
            return block
        ext = re.search(r'<wp:extent cx="(\d+)" cy="(\d+)"', block)
        if not ext:
            raise ValueError('Missing image extent')
        x, y = map(int, ext.groups())
        if any(f'r:embed="{i}"' in block for i in rviz_ids):
            # Crop the RViz controls and empty upper viewport in the document.
            crop = '<a:srcRect l="39800" t="41000" r="600" b="3500"/>'
            if '<a:srcRect' in block:
                block = re.sub(r'<a:srcRect\b[^>]*/>', crop, block, count=1)
            else:
                block = block.replace('<a:stretch>', crop + '<a:stretch>', 1)
            if crop not in block:
                raise ValueError('RViz crop was not inserted')
            width, height = x * .596, y * .555
            scale = min(3.4 * 914400 / width, 2.1 * 914400 / height)
        else:
            width, height = x, y
            scale = min(1., 5.8 * 914400 / width, 3.25 * 914400 / height)
        old, new = f'cx="{x}" cy="{y}"', f'cx="{round(width*scale)}" cy="{round(height*scale)}"'
        if block.count(old) != 2:
            raise ValueError(f'Unexpected extent occurrences: {block.count(old)}')
        return block.replace(old, new)


    doc = re.sub(r'<wp:inline\b.*?</wp:inline>', resize, doc, flags=re.S)
    page_headings = (
        '2. Влияние качества связи', '2. Без помех — карта',
        '2. Задержка 100 мс — карта', '2. Потери 1% — карта',
        '3. Вклад совместной оптимизации', '3. Временный обрыв и вывод',
    )

    def start_page(match):
        paragraph = match.group()
        if not any(text in paragraph for text in page_headings):
            return paragraph
        if '<w:pPr>' in paragraph:
            return paragraph.replace('</w:pPr>', '<w:pageBreakBefore/></w:pPr>', 1)
        return re.sub(r'^(<w:p\b[^>]*>)', r'\1<w:pPr><w:pageBreakBefore/></w:pPr>', paragraph)

    doc = re.sub(r'<w:p\b[^>]*>.*?</w:p>', start_page, doc, flags=re.S)
    data['word/document.xml'] = doc.encode('utf-8')
    tmp = DOCX.with_suffix('.tmp')
    with ZipFile(tmp, 'w', ZIP_DEFLATED) as out:
        for name, content in data.items():
            out.writestr(name, content)
    tmp.replace(DOCX)
    with ZipFile(DOCX) as verify:
        if verify.testzip() is not None or len([p for p in verify.namelist() if p.startswith('word/media/')]) != 10:
            raise ValueError('DOCX failed integrity/image count check')
    print('Created', DOCX, 'with', len(ids), 'embedded images')
    DOCX.replace(OUTDIR / DOCX.name)
