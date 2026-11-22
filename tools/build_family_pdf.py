#!/usr/bin/env python3
"""Локальний PDF зі зрізу реєстрів і перевіреного редакційного плану. Без мережі."""
import argparse
import hashlib
import json
import shutil
import tempfile
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from research_metrics import load, metrics

STATUS = {'supported': 'Добре обґрунтовано', 'accepted_working': 'Робочий зв’язок',
          'candidate': 'Кандидат', 'unresolved': 'Не вирішено', 'rejected': 'Відхилено'}
DECISIONS = {'continue': 'Пошук триває', 'goal_reached': 'Погоджену мету досягнуто',
             'paused_input': 'Очікуємо потрібну дію', 'paused_resource': 'Пауза через ресурс',
             'stopped_low_yield': 'Доступний перспективний пошук завершено'}
LEVELS = {'high': 'висока', 'medium': 'середня', 'low': 'низька', 'undetermined': 'не визначено'}
NATURES = {'biological': 'Біологічний', 'adoptive': 'Усиновлення',
           'step': 'Вітчим / мачуха', 'household': 'Спільне домогосподарство',
           'other': 'Інший', 'unspecified': 'Природу не встановлено'}
SOURCE_KINDS = {'family_testimony': 'Родинне свідчення', 'original_record': 'Оригінальний запис',
                'derivative_index': 'Похідний покажчик', 'research_report': 'Дослідницький звіт',
                'tree_assertion': 'Твердження з дерева', 'catalog': 'Каталог',
                'historical_copy': 'Історична копія', 'reference_work': 'Довідкова праця'}
KIT_FEEDBACK_URL = 'https://andriipopovych.github.io/genealogy-kit/#vidhuk'


@dataclass
class TreeNode:
    person_id: str
    link: Optional[dict] = None
    parents: list = field(default_factory=list)


def tree_panels(root_id, links):
    """Зберігає кожне ребро один раз і продовжує великі гілки на нових схемах."""
    outgoing = defaultdict(deque)
    for link in links:
        outgoing[link['roles']['child']].append(link)
    pending = deque([root_id])
    while pending:
        root = TreeNode(pending.popleft())
        if not outgoing[root.person_id] and root.person_id != root_id:
            continue
        frontier = deque([(root, 0)])
        edges_left = 8
        while frontier:
            node, depth = frontier.popleft()
            parents = outgoing[node.person_id]
            while parents and depth < 3 and edges_left:
                link = parents.popleft()
                parent = TreeNode(link['roles']['parent'], link)
                node.parents.append(parent)
                frontier.append((parent, depth + 1))
                edges_left -= 1
            if parents and node.person_id not in pending:
                pending.append(node.person_id)
        yield root


def draw_tree(root, people, link_anchors, width):
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Flowable, Paragraph

    leaf_count = 0
    positions = {}

    def place(node, depth):
        nonlocal leaf_count
        if node.parents:
            rows = [place(parent, depth + 1) for parent in node.parents]
            row = (rows[0] + rows[-1]) / 2
        else:
            row = leaf_count
            leaf_count += 1
        positions[id(node)] = (node, depth, row)
        return row

    place(root, 0)
    columns = max(2, max(depth for _, depth, _ in positions.values()) + 1)
    gap, row_height, card_height = 23, 84, 74
    card_width = (width - gap * (columns - 1)) / columns
    height = leaf_count * row_height
    ink, muted = colors.HexColor('#18313c'), colors.HexColor('#51636b')
    connector = colors.HexColor('#637d79')
    name = ParagraphStyle('tree_name', fontName='KitBold', fontSize=9, leading=11, textColor=ink)
    details = ParagraphStyle('tree_detail', fontName='Kit', fontSize=7.5, leading=9, textColor=muted)

    def xy(node):
        _, depth, row = positions[id(node)]
        return depth * (card_width + gap), height - row_height * (row + 0.5)

    class FamilyTree(Flowable):
        def __init__(self):
            super().__init__()
            self.width, self.height = width, height

        def draw(self):
            canvas = self.canv
            canvas.setStrokeColor(connector)
            canvas.setLineWidth(0.8)
            for node, _, _ in positions.values():
                x, y = xy(node)
                for parent in node.parents:
                    px, py = xy(parent)
                    corner = x + card_width + gap / 2
                    canvas.lines(((x + card_width, y, corner, y),
                                  (corner, y, corner, py), (corner, py, px, py)))

            for node, _, _ in positions.values():
                x, y = xy(node)
                working = node.link and node.link['status'] == 'accepted_working'
                canvas.setFillColor(colors.HexColor('#f7ecd6' if working else '#eaf3ef'))
                canvas.setStrokeColor(colors.HexColor('#8d621d' if working else '#3e7164'))
                canvas.saveState()
                if working:
                    canvas.setDash(3, 2)
                canvas.roundRect(x, y - card_height / 2, card_width, card_height, 5, fill=1, stroke=1)
                canvas.restoreState()

                label = escape(people[node.person_id]['display_name'])
                para = Paragraph(label, name)
                _, used = para.wrap(card_width - 12, card_height)
                if used > 22:
                    # Повне ім’я лишається в розборі зв’язку.
                    label = people[node.person_id]['display_name']
                    while used > 22 and len(label) > 1:
                        label = label[: max(1, len(label) * 4 // 5)].rstrip()
                        para = Paragraph(escape(label) + '…', name)
                        _, used = para.wrap(card_width - 12, card_height)
                top = y + card_height / 2 - 7
                para.drawOn(canvas, x + 6, top - used)
                meta = escape(node.person_id)
                if node.link:
                    meta += ' / ' + escape(node.link['id']) + '<br/>' + NATURES[node.link.get('relationship_nature', 'unspecified')]
                    canvas.linkRect('', link_anchors[node.link['id']],
                                    (x, y - card_height / 2, x + card_width, y + card_height / 2),
                                    relative=1, thickness=0)
                if working:
                    meta += '<br/>Робочий перехід'
                info = Paragraph(meta, details)
                _, info_height = info.wrap(card_width - 12, card_height)
                info.drawOn(canvas, x + 6, top - used - 3 - info_height)

    return FamilyTree()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def local_file(root, value):
    path = Path(value)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('Потрібен відносний шлях усередині дослідження: ' + str(value))
    full = root / path
    if any(p.is_symlink() for p in (full, *full.parents)):
        raise ValueError('Символічні посилання не дозволені: ' + str(value))
    full.resolve().relative_to(root)
    if not full.is_file():
        raise ValueError('Файл відсутній: ' + str(value))
    return full


def web_url(value):
    if not value:
        return None
    parts = urlsplit(value)
    if parts.scheme not in {'http', 'https'} or not parts.hostname or parts.username or parts.password:
        raise ValueError('Непридатна адреса джерела; дозволено http/https без облікових даних.')
    if any(ord(c) < 32 for c in value):
        raise ValueError('Керівні символи в адресі джерела.')
    return value


def build(root, plan_path, output, font, bold_font=None):
    # Залежність необов’язкова для решти комплекту.
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak, Table, TableStyle, Image, KeepTogether

    root = Path(root).resolve()
    plan_path = local_file(root, Path(plan_path).as_posix())
    output = Path(output)
    if not output.is_absolute():
        output = root / output
    if output.is_symlink() or output.parent.is_symlink():
        raise ValueError('Каталог результату не може бути символічним посиланням.')
    if output.resolve().parent != root / 'exports' or output.exists():
        raise ValueError('Результат має бути новою папкою exports/<назва> дослідження.')
    input_paths = {plan_path, *(root / 'data' / (name + '.json') for name in ('people', 'sources', 'links', 'claims')),
                   root / 'data/searches.jsonl'}
    input_hashes = {path: digest(path.read_bytes()) for path in input_paths}
    rows = load(root, hashes=True)
    plan = json.loads(plan_path.read_text(encoding='utf-8-sig'))
    plan_version = plan.get('format_version', 1)
    if type(plan_version) is not int or plan_version not in {1, 2}:
        raise ValueError('Невідома версія редакційного плану.')
    for key in ('title', 'snapshot_at', 'audience', 'root_person_id', 'summary', 'decision'):
        if not plan.get(key):
            raise ValueError('У плані бракує ' + key)
    decision = plan['decision']
    if decision.get('status') not in DECISIONS or not decision.get('reason'):
        raise ValueError('Потрібне рішення про продовження/зупинку з причиною.')
    if plan['audience'] != 'owner' and not all(plan.get('privacy_review', {}).get(k) for k in ('by', 'scope', 'date')):
        raise ValueError('Для іншої аудиторії потрібна перевірка вмісту й медіа: privacy_review by/scope/date.')
    stats = metrics(*(rows[k] for k in ('people', 'links', 'sources', 'searches')), plan['root_person_id'])
    indexes = {kind: {record['id']: record for record in rows[name]}
               for kind, name in [('P', 'people'), ('S', 'sources'), ('C', 'claims'), ('L', 'links')]}
    refs = {('P', plan['root_person_id'])}
    links = [indexes['L'][ident] for ident in stats['ancestry']['link_ids']]
    source_ids, claim_ids = set(), set()
    for link in links:
        refs.add(('L', link['id']))
        refs.update(('P', ident) for ident in link['person_ids'])
        claim_ids.update(link['claim_ids'])
    sections = plan.get('sections', [])
    family_stories = plan.get('stories', [])
    for section in sections + family_stories:
        if not section.get('claim_ids') and not section.get('link_ids'):
            raise ValueError('Змістовний розділ потребує claim_ids або link_ids.')
        claim_ids.update(section.get('claim_ids', []))
        for ident in section.get('link_ids', []):
            link = indexes['L'][ident]
            refs.add(('L', ident))
            refs.update(('P', item) for item in link['person_ids'])
            claim_ids.update(link['claim_ids'])
    documents = {item['source_id']: item for item in plan.get('documents', [])}
    if len(documents) != len(plan.get('documents', [])):
        raise ValueError('Повтор source_id у документах плану.')
    for ident, item in documents.items():
        for image in item.get('images', []):
            for claim_id in image.get('claim_ids', []):
                if indexes['C'][claim_id]['source_id'] != ident:
                    raise ValueError('Твердження з іншого джерела в підписі зображення: ' + claim_id)
                claim_ids.add(claim_id)
    for ident in claim_ids:
        claim = indexes['C'][ident]
        refs.add(('C', ident))
        refs.update(('P', item) for item in claim['subject_person_ids'])
        source_ids.add(claim['source_id'])
    source_ids.update(documents)
    refs.update(('S', ident) for ident in source_ids)
    for kind, ident in refs:
        if ident not in indexes[kind]:
            raise ValueError('Невідомий ID: ' + kind + ':' + ident)
    # Сталі безпечні внутрішні імена; ID джерела не вставляється в PDF markup.
    anchors = {ident: 'source' + str(n) for n, ident in enumerate(sorted(source_ids))}
    claim_anchors = {ident: 'claim' + str(n) for n, ident in enumerate(sorted(claim_ids))}
    link_anchors = {ident: 'link' + str(n) for n, (kind, ident) in enumerate(sorted(refs)) if kind == 'L'}
    prepared = {}
    for ident in sorted(source_ids):
        source, item = indexes['S'][ident], documents.get(ident, {})
        viewer_url = web_url((source.get('digital_locator') or {}).get('viewer_url'))
        source_url = web_url(source.get('url'))
        images = []
        registered = {entry['path']: entry for entry in source.get('files', [])}
        if plan_version == 2 and item.get('image_paths'):
            raise ValueError('Версія 2 потребує структурованих images із перевіркою: ' + ident)
        figures = item.get('images', []) + [{'path': path} for path in item.get('image_paths', [])]
        if (plan_version == 2 and not figures and source['kind'] != 'family_testimony' and
                not item.get('unillustrated_reason', '').strip()):
            raise ValueError('Укажіть зображення або причину його відсутності для ' + ident)
        seen = set()
        for figure in figures:
            value = figure['path']
            if value in seen:
                raise ValueError('Повтор зображення в документі ' + ident + ': ' + value)
            seen.add(value)
            if value not in registered:
                raise ValueError('Зображення не зареєстровано в джерелі ' + ident + ': ' + value)
            path = local_file(root, value)
            if path.suffix.lower() not in {'.png', '.jpg', '.jpeg'}:
                raise ValueError('Для PDF використайте перевірений PNG/JPEG.')
            current_hash = digest(path.read_bytes())
            if current_hash != registered[value]['sha256']:
                raise ValueError('Зображення змінилося після перевірки: ' + value)
            input_hashes[path] = current_hash
            exact_url = web_url(figure.get('viewer_url')) or (viewer_url if len(figures) == 1 else None)
            review = figure.get('entry_review') or {}
            locator = figure.get('locator', '')
            if plan_version == 2:
                if (review.get('complete') is not True or not locator.strip() or
                        not all(review.get(key, '').strip() for key in ('by', 'date', 'scope'))):
                    raise ValueError('Для зображення потрібні локатор і перевірка повноти entry_review complete/by/date/scope: ' + value)
                if date.fromisoformat(review['date']).isoformat() != review['date']:
                    raise ValueError('Дата перевірки зображення має бути YYYY-MM-DD: ' + value)
                if not exact_url and not figure.get('no_viewer_reason', '').strip():
                    raise ValueError('Потрібен точний URL кадру або причина його відсутності: ' + value)
            images.append((path, figure, exact_url, review))
        prepared[ident] = (viewer_url, source_url, images, item)
    pdfmetrics.registerFont(TTFont('Kit', str(font)))
    pdfmetrics.registerFont(TTFont('KitBold', str(bold_font or font)))
    pdfmetrics.registerFontFamily('Kit', normal='Kit', bold='KitBold', italic='Kit', boldItalic='KitBold')
    ink, muted, teal = colors.HexColor('#18313c'), colors.HexColor('#51636b'), colors.HexColor('#126b69')
    styles = {
        'body': ParagraphStyle('body', fontName='Kit', fontSize=10, leading=15, textColor=ink, spaceAfter=8),
        'small': ParagraphStyle('small', fontName='Kit', fontSize=8, leading=11, textColor=muted, spaceAfter=6),
        'lead': ParagraphStyle('lead', fontName='Kit', fontSize=11, leading=17, textColor=ink, spaceAfter=12),
        'tile_value': ParagraphStyle('tile_value', fontName='KitBold', fontSize=19, leading=22, textColor=teal, spaceAfter=4),
        'caption': ParagraphStyle('caption', fontName='KitBold', fontSize=9, leading=12, textColor=ink, spaceBefore=4, spaceAfter=5),
        'title': ParagraphStyle('title', fontName='KitBold', fontSize=25, leading=31, textColor=ink, spaceAfter=18),
        'h1': ParagraphStyle('h1', fontName='KitBold', fontSize=17, leading=22, textColor=teal, spaceBefore=10, spaceAfter=10, keepWithNext=True),
        'h2': ParagraphStyle('h2', fontName='KitBold', fontSize=12, leading=17, textColor=ink, spaceBefore=8, spaceAfter=7, keepWithNext=True)}
    story = []

    def para(value, style='body'):
        return Paragraph(escape(str(value)).replace('\n', '<br/>'), styles[style])

    def add(value, style='body'):
        story.append(para(value, style))

    def assessment(value):
        return LEVELS.get(value['level'], value['level']) + ': ' + value['reason']

    def internal_link(ident, targets):
        return '<link href="#' + targets[ident] + '" color="#126b69">' + escape(ident) + '</link>'

    def external_link(url, label):
        return '<link href="' + escape(url, {'"': '&quot;'}) + '" color="#126b69">' + escape(label) + '</link>'

    def anchored(value, style, anchor):
        return Paragraph('<a name="' + anchor + '"/>' + escape(value), styles[style])

    def references(section):
        labels = [internal_link(ident, claim_anchors) for ident in section.get('claim_ids', [])]
        labels.extend(internal_link(ident, link_anchors) for ident in section.get('link_ids', []))
        story.append(Paragraph('Докази: ' + ', '.join(labels), styles['small']))

    content_width = A4[0] - 112
    add(plan['title'], 'title')
    add('Зріз: ' + plan['snapshot_at'] + '  •  Початкова особа: ' + indexes['P'][plan['root_person_id']]['display_name'], 'small')
    add(plan['summary'], 'lead')
    if plan.get('changes'):
        add('Що змінилося', 'h2')
        add(plan['changes'])
    add('Дослідження в цифрах', 'h1')
    tree_stats = stats['ancestry']
    coverage = stats['coverage']
    tiles = [
        (stats['ancestors_including_working'], 'Предків у біологічних та усиновлювальних лініях із робочими переходами'),
        (stats['ancestors_supported_only'], 'Предків лише з добре обґрунтованими переходами'),
        (1 + tree_stats['depth_including_working'], 'Поколінь разом із початковою особою та робочими переходами'),
        (stats['people_cards'], 'Карток осіб, включно з кандидатами'),
        (coverage['visually_reviewed_document_keys_count'], 'Матеріалів з однозначно зафіксованим візуальним оглядом'),
        (stats['source_records'], 'Записів у реєстрі джерел'),
    ]
    cards = [[
        [para(value, 'tile_value'), para(label, 'small')] for value, label in tiles[start:start + 3]
    ] for start in (0, 3)]
    table = Table(cards, colWidths=[content_width / 3] * 3, spaceAfter=10)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#edf4f2')),
        ('INNERGRID', (0, 0), (-1, -1), 3, colors.white),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 10),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 12),
        ('RIGHTPADDING', (0, 0), (-1, -1), 12),
    ]))
    story.append(table)
    add('Біологічні лінії: ' + str(stats['biological_ancestors_including_working']) +
        ' осіб. Лише через усиновлення: ' + str(stats['adoptive_only_ancestors_including_working']) +
        '. Лише в контекстній схемі: ' + str(stats['context_only_people']) + '.', 'small')
    add('Глибина в переходах від початкової особи: ' + str(tree_stats['depth_including_working']) +
        ' із робочими, ' + str(tree_stats['depth_supported_only']) + ' лише з добре обґрунтованими.', 'small')
    units = {'frame': 'кадри', 'page': 'сторінки', 'folio': 'аркуші'}
    for label, known in [('Візуально переглянуто', coverage['known_units']['visual']),
                         ('Повністю звірено візуально', coverage['fully_reviewed_units'])]:
        values = ', '.join(units.get(key, key) + ' ' + str(value) for key, value in sorted(known.items()))
        add(label + ': ' + (values or 'обсяг не встановлено') + '.', 'small')
    add(coverage['note'], 'small')
    if coverage['excluded']:
        add('Не включено до підрахунку покриття: ' + str(len(coverage['excluded'])) +
            ' записів пошуку. Причини наведено в розділі про межі дослідження.', 'small')

    story.append(PageBreak())
    for number, panel in enumerate(tree_panels(plan['root_person_id'], links)):
        if number:
            story.append(PageBreak())
            add('Продовження схеми: ' + indexes['P'][panel.person_id]['display_name'], 'h1')
        else:
            add('Родинне дерево', 'h1')
        add('Молодші особи ліворуч, старші праворуч. Пунктирна рамка позначає робочий перехід. Природу зв’язку підписано під іменем. Картки старших осіб відкривають розбір зв’язку. Повтор P-ID означає ту саму особу.', 'small')
        story.append(draw_tree(panel, indexes['P'], link_anchors, content_width))
    if not links:
        add('Прийнятих переходів від початкової особи ще немає.', 'small')
    if family_stories:
        add('Історії родини', 'h1')
        for section in family_stories:
            add(section['title'], 'h2')
            add(section['text'])
            references(section)
    for section in sections:
        add(section['title'], 'h1')
        add(section['text'])
        references(section)

    add('Поточна межа й наступна дія', 'h1')
    add(DECISIONS[decision['status']], 'h2')
    add(decision['reason'])
    if decision.get('next_action'):
        add('Далі: ' + decision['next_action'])
    if decision.get('reopen_when'):
        add('Умова повернення: ' + decision['reopen_when'])
    if coverage['excluded']:
        add('Межі підрахунку покриття', 'h2')
        for item in coverage['excluded']:
            add(item['id'] + ' — ' + item['reason'], 'small')

    if link_anchors or claim_anchors:
        story.append(PageBreak())
        add('Твердження й докази', 'h1')
    if link_anchors:
        add('Рішення щодо зв’язків', 'h2')
    family_edges = set(tree_stats['family_link_ids'])
    for ident in link_anchors:
        link = indexes['L'][ident]
        if link['kind'] == 'parent_child':
            roles = link['roles']
            label = (indexes['P'][roles['child']]['display_name'] + ' → ' +
                     indexes['P'][roles['parent']]['display_name'])
        else:
            label = ' · '.join(indexes['P'][item]['display_name'] for item in link['person_ids'])
        story.append(anchored(ident + '  ' + label, 'h2', link_anchors[ident]))
        add(STATUS[link['status']], 'small')
        if link['kind'] == 'parent_child':
            add('Природа зв’язку: ' + NATURES[link.get('relationship_nature', 'unspecified')], 'small')
            if ident in tree_stats['link_ids'] and ident not in family_edges:
                add('Контекстний перехід: цей шлях не збільшує число предків або глибину родоводу.', 'small')
        if link.get('basis'):
            add(link['basis'])
        add('Тотожність — ' + assessment(link['identity_confidence']), 'small')
        add('Спорідненість — ' + assessment(link['relationship_confidence']), 'small')
        for conflict in link.get('conflicts', []):
            add('Суперечності: ' + conflict)
        if link.get('alternative_search_scope') or link.get('alternatives'):
            add('Межі альтернатив: ' + str(link.get('alternative_search_scope', link.get('alternatives'))), 'small')
        if link.get('revisit_if'):
            add('Переглянути рішення, якщо: ' + link['revisit_if'], 'small')
        if link['claim_ids']:
            story.append(Paragraph('Твердження: ' + ', '.join(internal_link(item, claim_anchors) for item in link['claim_ids']), styles['small']))
    if claim_anchors:
        add('Твердження з джерел', 'h2')
    for ident in claim_anchors:
        claim = indexes['C'][ident]
        story.append(anchored(ident + '  ' + claim['normalized_statement'], 'h2', claim_anchors[ident]))
        story.append(Paragraph('Джерело: ' + internal_link(claim['source_id'], anchors) +
                               ' · ' + escape(str(claim['locator'])), styles['small']))
        add('Прочитання — ' + assessment(claim['reading_confidence']), 'small')
        if claim.get('derivation'):
            add('Виведення: ' + claim['derivation'], 'small')
    if source_ids:
        story.append(PageBreak())
        add('Документи й зображення', 'h1')
    for ident in sorted(source_ids):
        source = indexes['S'][ident]
        viewer_url, source_url, images, item = prepared[ident]
        intro = [anchored(ident + '  ' + source['title'], 'h2', anchors[ident]),
                 para(SOURCE_KINDS.get(source['kind'], source['kind']) + ' · ' + str(source['locator']), 'small')]
        if source_url:
            intro.append(Paragraph(external_link(source_url, 'Загальна адреса джерела'), styles['small']))
        if viewer_url and not images:
            intro.append(Paragraph(external_link(viewer_url, 'Відкрити кадр оригіналу'), styles['small']))
        if item.get('access_note'):
            intro.append(para(item['access_note'], 'small'))
        if item.get('unillustrated_reason'):
            intro.append(para('Зображення відсутнє: ' + item['unillustrated_reason'], 'small'))
        if not images:
            story.append(KeepTogether(intro))
        for index, (path, figure, exact_url, review) in enumerate(images, 1):
            pic = Image(str(path))
            factor = min(content_width / pic.imageWidth, 450 / pic.imageHeight, 1)
            pic.drawWidth, pic.drawHeight = pic.imageWidth * factor, pic.imageHeight * factor
            loc = figure.get('locator') or source['locator']
            label = ident + ' · зображення ' + str(index) + ' · ' + str(loc)
            block = (intro if index == 1 else []) + [para(label, 'caption'), pic, Spacer(1, 6)]
            if exact_url:
                block.append(Paragraph(external_link(exact_url, 'Відкрити цей кадр в оригінальному переглядачі'), styles['small']))
            else:
                reason = figure.get('no_viewer_reason') or 'точну адресу кадру не зафіксовано.'
                block.append(para('Точна адреса кадру відсутня: ' + reason, 'small'))
            if review.get('complete') is True:
                block.append(para('Перевірка кадру: ' + review['scope'] + ' · ' + review['by'] + ', ' + review['date'], 'small'))
            else:
                block.append(para('Повноту рядка для цього зображення ще потрібно засвідчити.', 'small'))
            if figure.get('claim_ids'):
                markup = ', '.join(internal_link(ident, claim_anchors) for ident in figure['claim_ids'])
                block.append(Paragraph('Твердження: ' + markup, styles['small']))
            block.append(Spacer(1, 8))
            story.append(KeepTogether(block))
    story.append(KeepTogether([
        para('Дослідження підготовлено за допомогою genealogy-kit.', 'h2'),
        Paragraph(external_link(KIT_FEEDBACK_URL, 'Поділитися досвідом дослідження'), styles['small']),
    ]))
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.pdf-', dir=output.parent))
    try:
        pdf = staging / 'report.pdf'
        doc = SimpleDocTemplate(str(pdf), pagesize=A4, leftMargin=50, rightMargin=50,
                                topMargin=43, bottomMargin=43, title=plan['title'], author='genealogy-kit')
        def footer(canvas, document):
            canvas.setFont('Kit', 8)
            canvas.setFillColor(muted)
            canvas.drawString(50, 25, 'Зріз ' + plan['snapshot_at'])
            canvas.drawRightString(A4[0] - 50, 25, str(document.page))
        doc.build(story, onFirstPage=footer, onLaterPages=footer)
        (staging / 'metrics.json').write_text(json.dumps(stats, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        if any(digest(path.read_bytes()) != before for path, before in input_hashes.items()):
            raise ValueError('Вхідний зріз змінився під час побудови; повторіть зі сталими даними.')
        manifest = {'snapshot_at': plan['snapshot_at'], 'topic': plan['title'], 'audience': plan['audience'],
                    'record_refs': [{'type': kind, 'id': ident, 'sha256': digest(json.dumps(indexes[kind][ident], ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode())} for kind, ident in sorted(refs)],
                    'input_files': [{'path': str(path.relative_to(root)), 'sha256': value} for path, value in sorted(input_hashes.items())],
                    'files': [{'path': str((output / path.name).relative_to(root)), 'sha256': digest(path.read_bytes())} for path in sorted(staging.iterdir())],
                    'privacy_revision': plan.get('privacy_review', {}).get('scope', 'owner-local'),
                    'local_status': 'draft', 'deployed_status': 'not_deployed',
                    'visual_qa': 'pending: перевірити всі сторінки й посилання перед передаванням'}
        (staging / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        staging.rename(output)
    except Exception:
        shutil.rmtree(staging)
        raise
    return output / 'report.pdf'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('plan', help='Відносний до root шлях редакційного JSON-плану')
    parser.add_argument('output', help='Нова папка exports/<назва>')
    parser.add_argument('--font', required=True, type=Path, help='Локальний TTF із українськими літерами')
    parser.add_argument('--bold-font', type=Path)
    args = parser.parse_args()
    try:
        print(build(args.root, args.plan, args.output, args.font, args.bold_font))
    except (ValueError, OSError, KeyError, TypeError, ImportError) as error:
        parser.exit(1, str(error) + '\n')
