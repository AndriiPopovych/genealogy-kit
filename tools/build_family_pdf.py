#!/usr/bin/env python3
"""Локальний PDF зі зрізу реєстрів і перевіреного редакційного плану. Без мережі."""
import argparse
import hashlib
import json
import shutil
import tempfile
from bisect import bisect_right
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
KIT_URL = 'https://andriipopovych.github.io/genealogy-kit/'
KIT_FEEDBACK_URL = KIT_URL + '#vidhuk'


@dataclass
class TreeNode:
    person_id: str
    link: Optional[dict] = None
    parents: list = field(default_factory=list)
    generation: int = 0
    continues: bool = False


def tree_panels(root_id, links, *, paginate=True):
    """Кожне ребро з’являється один раз, зокрема за спільного предка."""
    outgoing = defaultdict(deque)
    for link in links:
        outgoing[link['roles']['child']].append(link)
    pending = deque([(root_id, 0)])
    queued = {root_id}
    while pending:
        person_id, generation = pending.popleft()
        queued.remove(person_id)
        root = TreeNode(person_id, generation=generation)
        frontier = deque([root])
        edges_left = 5 if paginate else len(links)
        while frontier:
            node = frontier.popleft()
            parents = outgoing[node.person_id]
            within_depth = not paginate or node.generation - root.generation < 2
            while parents and within_depth and edges_left:
                link = parents.popleft()
                parent = TreeNode(link['roles']['parent'], link, generation=node.generation + 1)
                node.parents.append(parent)
                frontier.append(parent)
                edges_left -= 1
            node.continues = bool(parents)
            if node.continues and node.person_id not in queued:
                pending.append((node.person_id, node.generation))
                queued.add(node.person_id)
        if root.parents or person_id == root_id:
            yield root


def draw_tree(root, people, link_anchors, width=None, *, panel_numbers=None, panel_index=0):
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Flowable, Paragraph

    large = width is None
    panel_numbers = panel_numbers or {}
    layout = []
    frontier = [root]
    while frontier:
        node = frontier.pop()
        layout.append(node)
        frontier.extend(reversed(node.parents))
    rows = {}
    leaves = [node for node in layout if not node.parents]
    for i, node in enumerate(leaves):
        rows[id(node)] = i
    for node in reversed(layout):
        if node.parents:
            rows[id(node)] = (rows[id(node.parents[0])] + rows[id(node.parents[-1])]) / 2
    columns = max(node.generation for node in layout) - root.generation + 1
    gap = 24
    if large:
        card_width = 206
        width = columns * (card_width + gap) - gap
    else:
        card_width = (width - gap * (columns - 1)) / max(2, columns)
    ink, muted = colors.HexColor('#18313c'), colors.HexColor('#51636b')
    good, working = colors.HexColor('#3e7164'), colors.HexColor('#8d621d')
    style = ParagraphStyle('tree_name', fontName='KitBold', fontSize=12 if large else 10,
                           leading=14 if large else 12, textColor=ink)
    detail = ParagraphStyle('tree_details', fontName='Kit', fontSize=9 if large else 8,
                            leading=11 if large else 10, textColor=muted)
    cards = {}
    for node in layout:
        label = people[node.person_id]['display_name']
        title = Paragraph(escape(label), style)
        _, title_height = title.wrap(card_width - 16, 0)
        if not large:
            while title_height > 36 and len(label) > 1:
                label = label[:max(1, len(label) * 4 // 5)].rstrip()
                title = Paragraph(escape(label) + '…', style)
                _, title_height = title.wrap(card_width - 16, 0)
        meta = 'Покоління ' + str(node.generation) + ' · ' + escape(node.person_id)
        status = bool(node.link and node.link['status'] == 'accepted_working')
        if node.link:
            nature = NATURES[node.link.get('relationship_nature', 'unspecified')]
            meta += '<br/>' + escape(node.link['id']) + ' · ' + nature
        if status:
            meta += '<br/>Робочий перехід'
        more = None
        if node.continues:
            numbers = panel_numbers.get(node.person_id, [])
            later = bisect_right(numbers, panel_index)
            if later < len(numbers):
                more = numbers[later]
        info = Paragraph(meta, detail)
        _, info_height = info.wrap(card_width - 16, 0)
        cards[id(node)] = (title, title_height, info, info_height, status, more)
    card_height = max(63, max(t + m + 19 + (14 if more is not None else 0) for _, t, _, m, _, more in cards.values()))
    row_height = card_height + 11
    height = len(leaves) * row_height

    def xy(node):
        return (node.generation - root.generation) * (card_width + gap), height - row_height * (rows[id(node)] + .5)

    class FamilyTree(Flowable):
        def __init__(self):
            super().__init__()
            self.width, self.height = width, height

        def draw(self):
            canvas = self.canv
            for node in layout:
                x, y = xy(node)
                for i, parent in enumerate(node.parents):
                    px, py = xy(parent)
                    corner = x + card_width + gap * (i + 1) / (len(node.parents) + 1)
                    status = cards[id(parent)][4]
                    canvas.saveState()
                    canvas.setStrokeColor(working if status else good)
                    canvas.setLineWidth(1.1)
                    if status:
                        canvas.setDash(3, 2)
                    canvas.lines(((x + card_width, y, corner, y),
                                  (corner, y, corner, py), (corner, py, px, py)))
                    canvas.restoreState()

            for node in layout:
                x, y = xy(node)
                title, title_height, info, info_height, status, more = cards[id(node)]
                low = y - card_height / 2
                top = y + card_height / 2
                canvas.setFillColor(colors.HexColor('#f7ecd6' if status else '#eaf3ef'))
                canvas.setStrokeColor(working if status else good)
                canvas.saveState()
                if status:
                    canvas.setDash(3, 2)
                canvas.roundRect(x, low, card_width, card_height, 5, fill=1, stroke=1)
                canvas.restoreState()
                title.drawOn(canvas, x + 8, top - 7 - title_height)
                info.drawOn(canvas, x + 8, top - 10 - title_height - info_height)

                if node.link and node.link['id'] in link_anchors:
                    canvas.linkRect('', link_anchors[node.link['id']],
                                    (x, low + (14 if more is not None else 0), x + card_width, top),
                                    relative=1, thickness=0)
                if more is not None:
                    canvas.setFont('KitBold', 8)
                    canvas.setFillColor(good)
                    canvas.drawString(x + 8, low + 5, 'Далі → схема ' + str(more + 1))
                    canvas.linkRect('', 'tree' + str(more), (x, low, x + card_width, low + 14), relative=1, thickness=0)

    return FamilyTree()


def write_tree_pdf(path, plan, people, links):
    """Векторна схема на одному аркуші зі сталими ID для звірки зі звітом."""
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph

    tree = next(tree_panels(plan['root_person_id'], links, paginate=False))
    drawing = draw_tree(tree, people, {})
    margin = 40
    width = max(620, drawing.width + 2 * margin)
    inner = width - 2 * margin
    title = Paragraph(escape(plan['title']) + ' · Родинне дерево',
                      ParagraphStyle('poster_title', fontName='KitBold', fontSize=24, leading=29))
    legend_text = ('Зріз ' + plan['snapshot_at'] + '. Однаковий P-ID позначає ту саму особу. '
                   'Суцільна лінія показує добре обґрунтований перехід. Пунктир позначає робочий перехід. '
                   'На картках зазначено природу зв’язку та його ID зі звіту.')
    subtitle = escape(plan.get('subtitle') or '')
    legend = Paragraph((subtitle + '<br/>' if subtitle else '') + escape(legend_text),
                       ParagraphStyle('poster_legend', fontName='Kit', fontSize=10, leading=15))
    _, title_height = title.wrap(inner, 0)
    _, legend_height = legend.wrap(inner, 0)
    height = drawing.height + title_height + legend_height + 2 * margin + 26
    # Межа сторінки за поширеної 72-точкової одиниці PDF. Вміст лишається векторним.
    scale = min(1, 14000 / max(width, height))
    canvas = Canvas(str(path), pagesize=(width * scale, height * scale), pageCompression=1)
    canvas.setTitle(plan['title'] + ' · Родинне дерево')
    canvas.setAuthor('genealogy-kit')
    canvas.scale(scale, scale)
    title.drawOn(canvas, margin, height - margin - title_height)
    legend.drawOn(canvas, margin, height - margin - title_height - 10 - legend_height)
    drawing.drawOn(canvas, margin, margin)
    canvas.showPage()
    canvas.save()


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


def build(root, plan_path, output, font, bold_font=None, *, include_tree=False):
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
    quotes = plan.get('source_quotes', {})
    if (not isinstance(quotes, dict) or set(quotes) - claim_ids or
            not all(isinstance(value, str) and value.strip() for value in quotes.values())):
        raise ValueError('source_quotes потребує непорожніх цитат для C-ID, які вже використані у звіті.')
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

        def attach_image(value):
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
            return path

        for figure in figures:
            value = figure['path']
            path = attach_image(value)
            detail_path = None
            if 'detail_path' in figure or 'detail_caption' in figure:
                detail_value, caption = figure.get('detail_path'), figure.get('detail_caption')
                if not all(isinstance(field, str) and field.strip() for field in (detail_value, caption)):
                    raise ValueError('Збільшений фрагмент потребує detail_path і detail_caption: ' + value)
                detail_path = attach_image(detail_value)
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
            images.append((path, detail_path, figure, exact_url, review))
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
        'title': ParagraphStyle('title', fontName='KitBold', fontSize=30, leading=36, textColor=ink, spaceAfter=16),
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
    story.append(Spacer(1, 88))
    add('Родинне видання', 'small')
    add(plan['title'], 'title')
    if plan.get('subtitle'):
        add(plan['subtitle'], 'lead')
    add('Зріз ' + plan['snapshot_at'] + ' · Початкова особа ' + indexes['P'][plan['root_person_id']]['display_name'], 'small')
    story.append(Spacer(1, 36))
    contents = {'Підсумок і цифри': 'summary', 'Родинне дерево': 'tree0'}
    if family_stories:
        contents['Історії родини'] = 'stories'
    contents['Межі пошуку'] = 'scope'
    if claim_anchors or link_anchors:
        contents['Твердження й докази'] = 'evidence'
    if source_ids:
        contents['Архівний додаток'] = 'archive'
    for label in contents:
        story.append(Paragraph(internal_link(label, contents), styles['body']))
    story.append(PageBreak())
    story.append(anchored('Що вдалося встановити', 'h1', 'summary'))
    add(plan['summary'], 'lead')
    if plan.get('changes'):
        add('Що змінилося', 'h2')
        add(plan['changes'])
    add('Дослідження в цифрах', 'h1')
    tree_stats = stats['ancestry']
    coverage = stats['coverage']
    tiles = [
        (stats['ancestors_including_working'], 'Предків у біологічних та усиновлювальних лініях з урахуванням робочих переходів'),
        (stats['ancestors_supported_only'], 'Предків лише з добре обґрунтованими переходами'),
        (1 + tree_stats['depth_including_working'], 'Поколінь у біологічних та усиновлювальних лініях, включно з початковою особою'),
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
    add('Предки, до яких усі родовідні шляхи містять робочий перехід: ' +
        str(len(tree_stats['working_only_ancestor_ids'])) + '.', 'small')
    add('Біологічні лінії: ' + str(stats['biological_ancestors_including_working']) +
        ' осіб. Лише через усиновлення: ' + str(stats['adoptive_only_ancestors_including_working']) +
        '. Лише в контекстній схемі: ' + str(stats['context_only_people']) + '.', 'small')
    add('Глибина в переходах від початкової особи: ' + str(tree_stats['depth_including_working']) +
        ' із робочими, ' + str(tree_stats['depth_supported_only']) + ' лише з добре обґрунтованими.', 'small')
    units = {'frame': 'кадри', 'page': 'сторінки', 'folio': 'аркуші'}
    for label, known in [('Візуально переглянуто', coverage['known_units']['visual']),
                         ('Повністю звірено візуально', coverage['fully_reviewed_units']),
                         ('Автоматичне розпізнавання (OCR)', coverage['known_units']['ocr'])]:
        values = ', '.join(units.get(key, key) + ' ' + str(value) for key, value in sorted(known.items()))
        add(label + ': ' + (values or 'обсяг не встановлено') + '.', 'small')
    add(coverage['note'], 'small')
    if coverage['excluded']:
        add('Не включено до підрахунку покриття: ' + str(len(coverage['excluded'])) +
            ' записів пошуку. Причини наведено в розділі про межі дослідження.', 'small')

    story.append(PageBreak())
    panels = list(tree_panels(plan['root_person_id'], links))
    panel_numbers = defaultdict(list)
    for number, panel in enumerate(panels):
        panel_numbers[panel.person_id].append(number)
    for number, panel in enumerate(panels):
        if number:
            story.append(PageBreak())
        title = 'Родинне дерево' if not number else indexes['P'][panel.person_id]['display_name']
        story.append(anchored('Схема ' + str(number + 1) + ' · ' + title, 'h1', 'tree' + str(number)))
        if number:
            story.append(Paragraph(internal_link('← Оглядова схема', {'← Оглядова схема': 'tree0'}), styles['small']))
        else:
            add('Старші покоління праворуч. Суцільна лінія показує добре обґрунтований перехід. '
                'Пунктир позначає робочий перехід. Картки відкривають обґрунтування і продовження гілок. '
                'Однаковий P-ID позначає ту саму особу.', 'small')
        story.append(draw_tree(panel, indexes['P'], link_anchors, content_width,
                               panel_numbers=panel_numbers, panel_index=number))
    if not links:
        add('Прийнятих переходів від початкової особи ще немає.', 'small')
    story.append(PageBreak())
    if family_stories:
        story.append(anchored('Історії родини', 'h1', 'stories'))
        for section in family_stories:
            add(section['title'], 'h2')
            add(section['text'])
            references(section)
    for section in sections:
        add(section['title'], 'h1')
        add(section['text'])
        references(section)

    story.append(anchored('Поточна межа й наступна дія', 'h1', 'scope'))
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
        story.append(anchored('Твердження й докази', 'h1', 'evidence'))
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
        if ident in quotes:
            add('«' + quotes[ident] + '»')
        if claim.get('derivation'):
            add('Виведення: ' + claim['derivation'], 'small')
    if source_ids:
        story.append(PageBreak())
        story.append(anchored('Архівний додаток', 'h1', 'archive'))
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
        for index, (path, detail_path, figure, exact_url, review) in enumerate(images, 1):
            limit = 450
            detail_block = []
            if detail_path:
                detail = Image(str(detail_path))
                scale = min(content_width / detail.imageWidth, 140 / detail.imageHeight, 1)
                detail.drawWidth, detail.drawHeight = detail.imageWidth * scale, detail.imageHeight * scale
                limit -= detail.drawHeight + 12
                detail_block = [detail, para(figure['detail_caption'], 'small')]
            pic = Image(str(path))
            factor = min(content_width / pic.imageWidth, limit / pic.imageHeight, 1)
            pic.drawWidth, pic.drawHeight = pic.imageWidth * factor, pic.imageHeight * factor
            loc = figure.get('locator') or source['locator']
            label = ident + ' · зображення ' + str(index) + ' · ' + str(loc)
            block = (intro if index == 1 else []) + [pic, para(label, 'caption')] + detail_block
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
        para('Це дослідження виконано за допомогою genealogy-kit', 'h2'),
        Paragraph(external_link(KIT_URL, 'Сайт комплекту genealogy-kit'), styles['small']),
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
        if include_tree:
            write_tree_pdf(staging / 'tree.pdf', plan, indexes['P'], links)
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
    parser.add_argument('--tree', action='store_true', help='Додатково зберегти одноаркушеве дерево tree.pdf')
    args = parser.parse_args()
    try:
        print(build(args.root, args.plan, args.output, args.font, args.bold_font, include_tree=args.tree))
    except (ValueError, OSError, KeyError, TypeError, ImportError) as error:
        parser.exit(1, str(error) + '\n')
