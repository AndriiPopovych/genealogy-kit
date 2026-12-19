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
from typing import Optional
from datetime import date
from pathlib import Path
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
KIT_URL = 'https://rodovid.popovych.dev/'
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


def check_full_height(full, excerpt):
    """Звіряє розміри зареєстрованих растрів. Межі граф і текст звіряють на оригіналі."""
    from PIL import Image, ImageOps
    if full.suffix.lower() not in {'.png', '.jpg', '.jpeg'}:
        raise ValueError('Для звірки висоти вирізки потрібне зображення повного кадру.')
    with Image.open(full) as src, Image.open(excerpt) as part:
        width, height = ImageOps.exif_transpose(src).size
        part_width, part_height = ImageOps.exif_transpose(part).size
    if height != part_height or part_width > width:
        raise ValueError('Збережіть повну висоту оригіналу та його масштаб у вирізці.')


def build(root, plan_path, output, font, bold_font=None, *, include_tree=True):
    """Створює три формати. include_tree збережено для викликів попередніх версій."""
    # Залежність необов’язкова для решти комплекту.
    from family_tree import Tree
    from family_interactive import fan_data, image_regions
    from family_html import render_html, paragraph_html
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A3, A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, NextPageTemplate, Paragraph, Spacer, PageBreak, Table, TableStyle, Image, KeepTogether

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
    if type(plan_version) is not int or plan_version not in {1, 2, 3, 4}:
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
    narrative = sections + family_stories + ([plan['challenge']] if plan.get('challenge') else [])
    if plan.get('summary_refs'):
        narrative.append(plan['summary_refs'])
    for section in narrative:
        if not section.get('claim_ids') and not section.get('link_ids'):
            raise ValueError('Змістовний розділ потребує claim_ids або link_ids.')
        claim_ids.update(section.get('claim_ids', []))
        for ident in section.get('link_ids', []):
            link = indexes['L'][ident]
            refs.add(('L', ident))
            refs.update(('P', item) for item in link['person_ids'])
            claim_ids.update(link['claim_ids'])
    tree_people = {plan['root_person_id'], *(person for edge in links for person in edge['person_ids'])}
    marriages = [edge for edge in rows['links'] if edge['kind'] == 'spouses' and
                 edge['status'] in {'supported', 'accepted_working'} and tree_people.intersection(edge['person_ids'])]
    questions = plan.get('hypotheses', [])
    if len({q['link_id'] for q in questions}) != len(questions):
        raise ValueError('Повтор питання про один зв’язок.')
    for question in questions:
        edge = indexes['L'][question['link_id']]
        if edge['status'] not in {'candidate', 'unresolved', 'accepted_working'} or not edge['claim_ids']:
            raise ValueError('Питання потребує відкритої версії з джерельними підставами.')
        if not all(question.get(k, '').strip() for k in ('question', 'for', 'against')):
            raise ValueError('Поясніть питання, збіги й сумніви простою мовою.')
    for edge in marriages + [indexes['L'][q['link_id']] for q in questions]:
        refs.add(('L', edge['id']))
        refs.update(('P', person) for person in edge['person_ids'])
        claim_ids.update(edge['claim_ids'])
    fan = fan_data(plan, indexes, links, STATUS, LEVELS, NATURES)
    milestones = plan.get('life_events', [])
    for event in milestones:
        claim = indexes['C'][event['claim_id']]
        if event['person_id'] not in tree_people or event['person_id'] not in claim['subject_person_ids']:
            raise ValueError('Подія має стосуватися зазначеної людини на дереві.')
        if event['kind'] not in {'birth', 'death', 'marriage'} or not event.get('label', '').strip():
            raise ValueError('Укажіть вид події та перевірене формулювання дати.')
        claim_ids.add(claim['id'])
    documents = {item['source_id']: item for item in plan.get('documents', [])}
    if len(documents) != len(plan.get('documents', [])):
        raise ValueError('Повтор source_id у документах плану.')
    if plan_version >= 4:
        # План може включати бічну рідню та відкриту версію, якщо в реєстрі є шлях до родини.
        selected_links = {ident for kind, ident in refs if kind == 'L'}
        neighbors = defaultdict(set)
        for edge in rows['links']:
            if edge['status'] == 'rejected':
                continue
            if edge['status'] in {'supported', 'accepted_working'} or edge['id'] in selected_links:
                for pid in edge['person_ids']:
                    neighbors[pid].update(edge['person_ids'])
        related = {plan['root_person_id']}
        frontier = deque(related)
        while frontier:
            adjacent = neighbors[frontier.popleft()] - related
            related.update(adjacent)
            frontier.extend(adjacent)
        evidence = set()
        for lid in selected_links:
            edge = indexes['L'][lid]
            if not related.issuperset(edge['person_ids']):
                raise ValueError('Зв’язок поза родиною у плані: ' + lid)
            evidence.update(edge['claim_ids'])
        for cid in claim_ids - evidence:
            if not related.intersection(indexes['C'][cid]['subject_person_ids']):
                raise ValueError('Твердження поза родиною у плані: ' + cid)
        cited_sources = {indexes['C'][cid]['source_id'] for cid in claim_ids}
        if documents.keys() - cited_sources:
            raise ValueError('Для кожного документа вкажіть його підставу у родинному тексті або дереві.')

    for ident, item in documents.items():
        if plan_version >= 4:
            illustrated = set(item.get('claim_urls', {}))
            for figure in item.get('images', []):
                if not figure.get('claim_ids'):
                    raise ValueError('Зображення потребує твердження з родинної розповіді або дерева.')
                illustrated.update(figure['claim_ids'])
            if illustrated - claim_ids:
                raise ValueError('Зображення або адреса стосується твердження поза родинним текстом і деревом.')
        for cid, url in item.get('claim_urls', {}).items():
            if indexes['C'][cid]['source_id'] != ident or not web_url(url):
                raise ValueError('Посилання на запис потребує перевіреної адреси й твердження цього джерела.')
            claim_ids.add(cid)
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
    regions = {}
    assets = {}
    def asset(path):
        suffix = path.suffix.lower()
        if suffix not in {'.png', '.jpg', '.jpeg', '.pdf'}:
            raise ValueError('Локальний оригінал має бути зображенням або PDF.')
        assets[path] = 'sources/' + input_hashes[path] + suffix
        return assets[path]

    def original(item, registered):
        value = item.get('original_path')
        if not value:
            return None
        if value not in registered:
            raise ValueError('Локальний оригінал не зареєстровано: ' + value)
        path = local_file(root, value)
        input_hashes[path] = digest(path.read_bytes())
        if input_hashes[path] != registered[value]['sha256']:
            raise ValueError('Хеш оригіналу змінився: ' + value)
        return asset(path)

    for ident in sorted(source_ids):
        source, item = indexes['S'][ident], documents.get(ident, {})
        viewer_url = web_url((source.get('digital_locator') or {}).get('viewer_url'))
        source_url = web_url(source.get('url'))
        images = []
        registered = {entry['path']: entry for entry in source.get('files', [])}
        document_target = web_url(item.get('original_url')) or original(item, registered)
        if plan_version >= 2 and item.get('image_paths'):
            raise ValueError('Версія 2 потребує структурованих images із перевіркою: ' + ident)
        figures = item.get('images', []) + [{'path': path} for path in item.get('image_paths', [])]
        has_original = document_target or viewer_url or item.get('claim_urls')
        if (plan_version >= 2 and not figures and source['kind'] != 'family_testimony' and
                not (plan_version >= 3 and has_original) and not item.get('unillustrated_reason', '').strip()):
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
            asset(path)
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
            exact_url = exact_url or original(figure, registered)
            if plan_version >= 3 and not figure.get('transcription', '').strip():
                raise ValueError('Для кожного зображеного запису потрібна дослівна транскрипція: ' + value)
            review = figure.get('entry_review') or {}
            locator = figure.get('locator', '')
            if plan_version >= 2 or figure.get('regions') or figure.get('detail_claim_id'):
                if (review.get('complete') is not True or not locator.strip() or
                        not all(review.get(key, '').strip() for key in ('by', 'date', 'scope'))):
                    raise ValueError('Для зображення потрібні локатор і перевірка повноти entry_review complete/by/date/scope: ' + value)
                if date.fromisoformat(review['date']).isoformat() != review['date']:
                    raise ValueError('Дата перевірки зображення має бути YYYY-MM-DD: ' + value)
                if not exact_url and not figure.get('no_viewer_reason', '').strip():
                    raise ValueError('Потрібен точний URL кадру або причина його відсутності: ' + value)
            if plan_version >= 4:
                view = figure.get('view')
                if view not in {'page', 'spread', 'excerpt'} or not figure.get('row_locator', '').strip():
                    raise ValueError('Укажіть view і row_locator з місцем запису на зображенні: ' + value)
                if view == 'excerpt':
                    full = figure.get('original_path')
                    if full not in registered:
                        raise ValueError('Для вирізки потрібен зареєстрований повний кадр original_path.')
                    original(figure, registered)
                    check_full_height(local_file(root, full), path)
                if detail_path:
                    if not figure.get('detail_transcription', '').strip():
                        raise ValueError('Для додаткової вирізки потрібна власна detail_transcription.')
                    check_full_height(path, detail_path)
            regions[ident, path] = image_regions(figure, path, detail_path)
            images.append((path, detail_path, figure, exact_url, review))
        prepared[ident] = (viewer_url, source_url, images, item, document_target)

    def targets(claim_id):
        claim = indexes['C'][claim_id]
        viewer, general, images, item, document = prepared[claim['source_id']]
        if claim_id in item.get('claim_urls', {}):
            return [(item['claim_urls'][claim_id], claim['locator'])]
        matches = [(url, figure.get('locator') or claim['locator']) for _, _, figure, url, _ in images
                   if url and claim_id in figure.get('claim_ids', [])]
        if matches:
            return matches
        url = document or (viewer if not images else None)
        if url:
            return [(url, claim['locator'])]
        return []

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

    def evidence_markup(claim_id):
        claim = indexes['C'][claim_id]
        title = indexes['S'][claim['source_id']]['title']
        citations = [external_link(url, title + ' · ' + str(loc)) for url, loc in targets(claim_id)]
        if not citations:
            citations = ['<link href="#' + anchors[claim['source_id']] + '" color="#126b69">' +
                         escape(title + ' · ' + str(claim['locator'])) + '</link>']
        if not targets(claim_id) and prepared[claim['source_id']][1]:
            citations.append(external_link(prepared[claim['source_id']][1], 'Сторінка джерела'))
        return ' / '.join(citations)

    def references(section):
        claims = dict.fromkeys(section.get('claim_ids', []))
        for ident in section.get('link_ids', []):
            claims.update(dict.fromkeys(indexes['L'][ident]['claim_ids']))
        groups = defaultdict(list)
        for ident in claims:
            groups[evidence_markup(ident)].append(ident)
        for markup, ids in groups.items():
            paragraph = Paragraph(markup, styles['small'])
            paragraph.proof_ids = ids
            story.append(paragraph)

    events = defaultdict(list)
    dated_marriages = set()
    for event in milestones:
        cid = event['claim_id']
        label = event['label']
        if event['kind'] == 'marriage':
            pairs = [edge for edge in marriages if cid in edge['claim_ids'] and event['person_id'] in edge['person_ids']]
            if len(pairs) == 1:
                edge = pairs[0]
                dated_marriages.add((edge['id'], event['person_id']))
                label += ' · ' + STATUS[edge['status']] + ' · впевненість ' + LEVELS[edge['relationship_confidence']['level']]
        urls = targets(cid)
        for url, loc in urls or [('', indexes['C'][cid]['locator'])]:
            value = label if url else label + ' · опис джерела, ' + str(loc)
            events[event['person_id'], event['kind']].append((value, url or 'index.html#' + claim_anchors[cid]))
    for edge in marriages:
        for person in tree_people.intersection(edge['person_ids']):
            if (edge['id'], person) in dated_marriages:
                continue
            names = ', '.join(indexes['P'][p]['display_name'] for p in edge['person_ids'] if p != person)
            events[person, 'marriage'].append((names + ' · ' + STATUS[edge['status']] +
                                               ' · впевненість ' + LEVELS[edge['relationship_confidence']['level']], ''))
    tree = Tree(plan['root_person_id'], indexes['P'], links, events, STATUS, LEVELS, NATURES)

    content_width = A4[0] - 112
    styles['masthead'] = ParagraphStyle('masthead', fontName='KitBold', fontSize=27, leading=33,
                                        textColor=colors.white, spaceBefore=8, spaceAfter=10)
    styles['mastmeta'] = ParagraphStyle('mastmeta', fontName='Kit', fontSize=10, leading=15,
                                        textColor=colors.HexColor('#e2efe7'))
    heading = [para('РОДИННЕ ДОСЛІДЖЕННЯ', 'mastmeta'), para(plan['title'], 'masthead')]
    if plan.get('subtitle'):
        heading.append(para(plan['subtitle'], 'mastmeta'))
    heading.append(para(plan['snapshot_at'] + '   ·   ' + indexes['P'][plan['root_person_id']]['display_name'], 'mastmeta'))
    masthead = Table([[heading]], colWidths=[content_width], spaceAfter=18)
    masthead.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),colors.HexColor('#214e42')),
                                  ('LEFTPADDING',(0,0),(-1,-1),20), ('RIGHTPADDING',(0,0),(-1,-1),20),
                                  ('TOPPADDING',(0,0),(-1,-1),18), ('BOTTOMPADDING',(0,0),(-1,-1),18)]))
    masthead.family_heading = True
    story.append(masthead)
    add(plan['summary'], 'lead')
    if plan.get('summary_refs'):
        references(plan['summary_refs'])
    if plan.get('changes'):
        add('Що змінилося', 'h2')
        add(plan['changes'])
    contents = {'Родинне дерево': 'overview'}
    if family_stories:
        contents['Історії родини'] = 'stories'
    if link_anchors or claim_anchors:
        contents['Твердження й докази'] = 'evidence'
    if source_ids:
        contents['Архівний додаток'] = 'archive'
    contents['Наступні кроки'] = 'scope'
    story.append(Paragraph(' · '.join(internal_link(label, contents) for label in contents), styles['small']))
    add('Дослідження в цифрах', 'h1')
    tree_stats = stats['ancestry']
    coverage = stats['coverage']
    tiles = [
        (stats['ancestors_including_working'], 'Предків у встановлених і робочих лініях'),
        (stats['ancestors_supported_only'], 'Із них мають добре обґрунтований шлях до родини'),
        (1 + tree_stats['depth_including_working'], 'Поколінь, включно з початковою особою'),
        (coverage['known_units']['visual'].get('frame', '—'), 'Кадрів із зафіксованим оглядом'),
        (coverage['fully_reviewed_units'].get('frame', '—'), 'Кадрів прочитано повністю'),
        (stats['source_records'], 'Джерел у дослідженні'),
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
                         ('Повністю звірено візуально', coverage['fully_reviewed_units']),
                         ('Автоматичне розпізнавання (OCR)', coverage['known_units']['ocr'])]:
        values = ', '.join(units.get(key, key) + ' ' + str(value) for key, value in sorted(known.items()))
        add(label + ': ' + (values or 'обсяг не встановлено') + '.', 'small')
    for key, label in [('reviewed_archive_cases', 'Архівних справ із зафіксованим оглядом'),
                       ('downloaded_archive_cases', 'Архівних справ із підтвердженим повним завантаженням')]:
        value = stats[key]
        add(label + ' · ' + (str(value) if value is not None else 'обсяг не встановлено'), 'small')
    add(coverage['note'], 'small')
    if coverage['excluded']:
        add('Не включено до підрахунку покриття: ' + str(len(coverage['excluded'])) +
            ' записів пошуку. Причини наведено в розділі про межі дослідження.', 'small')

    story.append(PageBreak())
    story.append(anchored('Родинне дерево', 'h1', 'overview'))
    add('Почніть зліва й простежте лінії до старших поколінь. Пунктир веде до людини, чий зв’язок із родиною ще перевіряємо. Окремий PDF дозволяє збільшити кожну картку.', 'body')
    overview = tree.overview(content_width, 480)
    story.append(overview)
    if not links:
        add('Прийнятих переходів від початкової особи ще немає.', 'small')
    if family_stories:
        story.append(anchored('Історії родини', 'h1', 'stories'))
        for section in family_stories:
            add(section['title'], 'h2')
            add(section['text'])
            references(section)
    if plan.get('challenge'):
        add('Що ускладнило пошук', 'h2')
        add(plan['challenge']['text'])
        references(plan['challenge'])

    def new_sheet(template):
        # Послідовні ілюстрації використовують один розрив між ними.
        if len(story) >= 2 and isinstance(story[-1], PageBreak) and isinstance(story[-2], NextPageTemplate):
            del story[-2:]
        story.extend([NextPageTemplate(template), PageBreak()])

    def plate_image(path):
        # Браузер враховує EXIF. Для PDF застосовуємо ту саму орієнтацію,
        # зберігаючи зареєстрований файл і його адресу в HTML.
        from io import BytesIO
        from PIL import Image as PILImage, ImageOps
        with PILImage.open(path) as src:
            if src.getexif().get(274, 1) == 1:
                return Image(str(path))
            data = BytesIO()
            ImageOps.exif_transpose(src).convert('RGB').save(data, format='PNG')
        data.seek(0)
        pic = Image(data)
        pic.filename = str(path)
        return pic

    def figure_block(ident, path, detail_path, figure, exact_url, review):
        loc = str(figure.get('locator') or indexes['S'][ident]['locator'])
        plates = [(path, loc, figure.get('transcription'), figure.get('translation'))]
        if detail_path:
            plates.append((detail_path, figure['detail_caption'], figure.get('detail_transcription'),
                           figure.get('detail_translation')))
        for raster, label, transcript, translation in plates:
            pic = plate_image(raster)
            if raster == path:
                pic.regions = regions[ident, path]
            wide = pic.imageWidth > pic.imageHeight
            spread = raster == path and figure.get('view') == 'spread'
            sheet = A3 if spread else A4
            page_size = landscape(sheet) if wide else sheet
            template = 'spread' if spread else 'plate'
            new_sheet(template + ('-wide' if wide else ''))
            width, height = page_size
            usable_width, usable_height = width - 60, height - 88
            title = para(ident + ' · ' + (label if raster == path else 'Збільшена частина кадру'), 'h2')
            row = (figure.get('row_locator') or loc) if raster == path else figure['detail_caption']
            position = para(row, 'caption')
            transcription = para(transcript or 'Для цього попереднього видання транскрипцію не внесено.', 'body')
            captions = [position, para('Транскрипція', 'caption'), transcription]
            if translation:
                captions.extend([para('Переклад українською', 'caption'), para(translation)])
            if exact_url:
                captions.append(Paragraph(external_link(exact_url, 'Відкрити оригінал · ' + loc), styles['small']))
            else:
                captions.append(para(figure.get('no_viewer_reason') or 'Точну адресу кадру не зафіксовано.', 'small'))
            if not review.get('complete'):
                captions.append(para('Повноту рядка ще потрібно засвідчити.', 'small'))
            # Короткі підписи повністю вміщуються під кадром. Довгі транскрипції
            # починаються там само й продовжуються на наступному аркуші.
            text_height = sum(part.wrap(usable_width, usable_height)[1] + part.getSpaceBefore() +
                              part.getSpaceAfter() for part in [title, *captions])
            image_height = max(usable_height * 0.52, usable_height - text_height - 2)
            scale = min(usable_width / pic.imageWidth, image_height / pic.imageHeight)
            pic.drawWidth, pic.drawHeight = pic.imageWidth * scale, pic.imageHeight * scale
            story.extend([title, pic, *captions])
        new_sheet('text')

    placed = set()
    for section in sections:
        add(section['title'], 'h1')
        add(section['text'])
        references(section)
        for ident, (_, _, images, _, _) in prepared.items():
            for path, detail_path, figure, exact_url, review in images:
                if (ident, path) not in placed and set(figure.get('claim_ids', [])).intersection(section.get('claim_ids', [])):
                    figure_block(ident, path, detail_path, figure, exact_url, review)
                    placed.add((ident, path))
    if coverage['excluded']:
        add('Які огляди враховано лише частково', 'h2')
        for item in coverage['excluded']:
            add(item['id'] + ' — ' + item['reason'], 'small')

    if link_anchors or claim_anchors:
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
        story.append(Paragraph(evidence_markup(ident), styles['small']))
        story[-1].proof_ids = [ident]
        add('Прочитання — ' + assessment(claim['reading_confidence']), 'small')
        if ident in quotes:
            add('«' + quotes[ident] + '»')
        if claim.get('derivation'):
            add('Виведення: ' + claim['derivation'], 'small')
    if source_ids:
        story.append(anchored('Покажчик джерел', 'h1', 'archive'))
    for ident in sorted(source_ids):
        source = indexes['S'][ident]
        viewer_url, source_url, images, item, document_target = prepared[ident]
        intro = [anchored(ident + '  ' + source['title'], 'h2', anchors[ident]),
                 para(SOURCE_KINDS.get(source['kind'], source['kind']) + ' · ' + str(source['locator']), 'small')]
        if source_url:
            intro.append(Paragraph(external_link(source_url, 'Загальна адреса джерела'), styles['small']))
        if viewer_url and not images:
            intro.append(Paragraph(external_link(viewer_url, 'Відкрити кадр оригіналу'), styles['small']))
        if item.get('access_note'):
            intro.append(para(item['access_note'], 'small'))
        if item.get('unillustrated_reason'):
            intro.append(para(item['unillustrated_reason'], 'small'))
        if document_target:
            intro.append(Paragraph(external_link(document_target, 'Відкрити оригінальний документ'), styles['small']))
        story.append(KeepTogether(intro))
        for path, detail_path, figure, exact_url, review in images:
            if (ident, path) not in placed:
                figure_block(ident, path, detail_path, figure, exact_url, review)
    story.append(anchored('Наступні кроки', 'h1', 'scope'))
    add(DECISIONS[decision['status']], 'h2')
    add(decision['reason'])
    if decision.get('next_action'):
        add('Далі: ' + decision['next_action'])
    if decision.get('reopen_when'):
        add('Умова повернення: ' + decision['reopen_when'])
    credit = 'Дослідження підготовлено за допомогою genealogy-kit.'
    colophon = Paragraph(external_link(KIT_URL, credit) + ' · ' +
                         external_link(KIT_FEEDBACK_URL, 'Залишити відгук'), styles['small'])
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.pdf-', dir=output.parent))
    try:
        pdf = staging / 'report.pdf'
        doc = BaseDocTemplate(str(pdf), pagesize=A4, title=plan['title'], author='genealogy-kit')
        def footer(canvas, document):
            width = document.pageTemplate.pagesize[0]
            canvas.setStrokeColor(colors.HexColor('#cad6ce'))
            canvas.line(50, 37, width-50, 37)
            canvas.setFont('Kit', 8)
            canvas.setFillColor(muted)
            canvas.drawString(50, 25, 'Зріз ' + plan['snapshot_at'])
            canvas.drawCentredString(width/2, 25, credit)
            credit_width = pdfmetrics.stringWidth(credit, 'Kit', 8)
            canvas.linkURL(KIT_FEEDBACK_URL, ((width-credit_width)/2, 22, (width+credit_width)/2, 34))
            canvas.drawRightString(width - 50, 25, str(document.page))
        for name, size, side, vertical in [('text', A4, 50, 43), ('plate', A4, 24, 38),
                                           ('plate-wide', landscape(A4), 24, 38),
                                           ('spread', A3, 24, 38), ('spread-wide', landscape(A3), 24, 38)]:
            frame = Frame(side, vertical, size[0]-2*side, size[1]-2*vertical, id=name)
            doc.addPageTemplates(PageTemplate(id=name, frames=[frame], pagesize=size, onPage=footer))
        for path, relative in assets.items():
            dest = staging / relative
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(path, dest)
        hypotheses = []
        for question in questions:
            edge = indexes['L'][question['link_id']]
            evidence = ''.join('<p>' + paragraph_html(escape(indexes['C'][cid]['normalized_statement']) +
                               ' · ' + evidence_markup(cid)) + '</p>' for cid in edge['claim_ids'])
            hypotheses.append((edge, question['question'], question['for'] + ' ' + question['against'], evidence))
        render_html(staging / 'index.html', plan, story + [colophon], overview, tree, assets,
                    hypotheses, fan, indexes['C'], claim_anchors, link_anchors)
        tree.poster(staging / 'tree.pdf', plan['title'], plan['snapshot_at'], plan.get('subtitle'))
        panels = list(tree_panels(plan['root_person_id'], links))
        if len(panels) > 1:
            # HTML дозволяє збільшити ціле дерево. У PDF додаємо читабельні сторінки для окремих гілок.
            after_overview = story.index(overview) + 1
            panel_pages = []
            panel_numbers = defaultdict(list)
            for number, panel in enumerate(panels):
                panel_numbers[panel.person_id].append(number)
            for number, panel in enumerate(panels):
                title = indexes['P'][panel.person_id]['display_name']
                panel_pages.extend([PageBreak(), anchored(f'Схема {number + 1} · {title}', 'h1', f'tree{number}')])
                if number:
                    panel_pages.append(Paragraph('<link href="#tree0">← До першої схеми</link>', styles['small']))
                panel_pages.append(draw_tree(panel, indexes['P'], link_anchors, content_width,
                                             panel_numbers=panel_numbers, panel_index=number))
            story[after_overview:after_overview] = panel_pages + [PageBreak()]
        story.append(colophon)
        doc.build(story)
        (staging / 'metrics.json').write_text(json.dumps(stats, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        if any(digest(path.read_bytes()) != before for path, before in input_hashes.items()):
            raise ValueError('Вхідний зріз змінився під час побудови; повторіть зі сталими даними.')
        manifest = {'snapshot_at': plan['snapshot_at'], 'topic': plan['title'], 'audience': plan['audience'],
                    'record_refs': [{'type': kind, 'id': ident, 'sha256': digest(json.dumps(indexes[kind][ident], ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode())} for kind, ident in sorted(refs)],
                    'input_files': [{'path': str(path.relative_to(root)), 'sha256': value} for path, value in sorted(input_hashes.items())],
                    'files': [{'path': str((output / path.relative_to(staging)).relative_to(root)), 'sha256': digest(path.read_bytes())} for path in sorted(staging.rglob('*')) if path.is_file()],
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
    parser.add_argument('--tree', action='store_true', help='Сумісність із попереднім викликом. tree.pdf входить до кожного видання.')
    args = parser.parse_args()
    try:
        print(build(args.root, args.plan, args.output, args.font, args.bold_font))
    except (ValueError, OSError, KeyError, TypeError, ImportError) as error:
        parser.exit(1, str(error) + '\n')
