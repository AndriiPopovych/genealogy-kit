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


def story_passages(item):
    """Текст одним блоком або послідовність авторських епізодів із власними посиланнями."""
    if 'passages' not in item:
        return [item]
    parts = item['passages']
    if item.get('text') or item.get('claim_ids') or item.get('link_ids'):
        raise ValueError('Для passages перенесіть текст і посилання у відповідні епізоди.')
    if not isinstance(parts, list) or not parts or not all(isinstance(p, dict) and
            isinstance(p.get('text'), str) and p['text'].strip() for p in parts):
        raise ValueError('Кожен епізод passages потребує тексту.')
    return parts


def reviewed_focus(review, items, stories, claims, links, related, evidence):
    """Перевіряє редакційний вибір. Службові нотатки залишаються в плані."""
    if not isinstance(review, dict) or not isinstance(review.get('reason'), str) or not review['reason'].strip():
        raise ValueError('story_review потребує пояснення редакційного вибору.')
    ideas, focus = review.get('considered'), review.get('focus')
    if not isinstance(ideas, list) or 'focus' not in review:
        raise ValueError('У story_review зазначте розглянуті теми та focus або null.')
    if not ideas and (evidence or any(related.intersection(c['subject_person_ids']) for c in claims.values())):
        raise ValueError('У story_review зазначте, які родинні записи перечитали перед вибором сюжету.')
    candidates = {}
    for idea in ideas:
        if not isinstance(idea, dict):
            raise ValueError('Розглянута тема потребує назви й записів.')
        title, ids = idea.get('title'), idea.get('claim_ids')
        if not isinstance(title, str) or not title.strip() or title in candidates or not isinstance(ids, list) or not ids:
            raise ValueError('Розглянута тема потребує окремої назви та claim_ids.')
        for cid in ids:
            if not isinstance(cid, str) or cid not in claims or not (cid in evidence or related.intersection(claims[cid]['subject_person_ids'])):
                raise ValueError('Тема story_review потребує твердження, пов’язаного з родиною.')
        candidates[title] = set(ids)
    if focus is None:
        if stories:
            raise ValueError('Для виділеної історії зазначте focus у story_review.')
        return None
    selected = [item for item in items if item.get('title') == focus]
    if not isinstance(focus, str) or focus not in candidates or len(selected) != 1:
        raise ValueError('focus має називати одну розглянуту тему і відповідний розділ видання.')
    used = set()
    for part in story_passages(selected[0]):
        used.update(part.get('claim_ids', []))
        for lid in part.get('link_ids', []):
            used.update(links[lid]['claim_ids'])
    if not candidates[focus] <= used:
        raise ValueError('Покажіть у вибраній історії документи, на яких ґрунтується редакційний вибір.')
    return selected[0]


def build(root, plan_path, output, font, bold_font=None, *, include_tree=True):
    """Створює три формати. include_tree збережено для викликів попередніх версій."""
    # Залежність необов’язкова для решти комплекту.
    from family_tree import Tree
    from family_book import BookPages, reader_blocks, compose_block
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
    if type(plan_version) is not int or plan_version not in {1, 2, 3, 4, 5, 6, 7}:
        raise ValueError('Невідома версія редакційного плану.')
    authored = plan_version == 7
    viewer_file = 'materials.html' if authored else 'index.html'
    required = ('title', 'snapshot_at', 'audience', 'root_person_id')
    if not authored:
        required += ('summary', 'decision')
    for key in required:
        if not plan.get(key):
            raise ValueError('У плані бракує ' + key)
    if authored:
        from authored_edition import manuscript_files, check_reader_links
        if any(k in plan for k in ('summary', 'decision', 'sections', 'stories', 'reader_blocks', 'story_review', 'challenge', 'closing')):
            raise ValueError('Передайте авторський текст у manuscript. Опис джерел не задає композицію.')
        if not plan.get('claim_ids') and not plan.get('link_ids'):
            raise ValueError('Вкажіть джерельні підстави рукопису в claim_ids або link_ids.')
        handoff, local_references = manuscript_files(root, plan.get('manuscript'), local_file)
        input_hashes.update({p: digest(p.read_bytes()) for p in handoff.values()})
    decision = plan.get('decision', {})
    if not authored and (decision.get('status') not in DECISIONS or not decision.get('reason')):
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
    items = sections + family_stories
    narrative = [part for item in items for part in story_passages(item)]
    if authored:
        narrative.append(plan)
    blocks = reader_blocks(plan)
    narrative.extend(row for block in blocks for row in block.get('items', []))
    if plan.get('challenge'):
        narrative.append(plan['challenge'])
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
    focus = None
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
        if 5 <= plan_version <= 6:
            focus = reviewed_focus(plan.get('story_review'), items, family_stories, indexes['C'],
                                   indexes['L'], related, evidence)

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
    for part in narrative:
        if 'when' in part and not (isinstance(part['when'], str) and part['when'].strip()):
            raise ValueError('Для дати епізоду when потрібен непорожній підпис.')
        if 'quote_claim_id' in part and (part['quote_claim_id'] not in part.get('claim_ids', []) or
                                        part['quote_claim_id'] not in quotes):
            raise ValueError('quote_claim_id потребує дослівної цитати у source_quotes та посилання у цьому епізоді.')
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
                if view not in {'page', 'spread', 'excerpt', 'illustration'} or not figure.get('row_locator', '').strip():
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
    ink, muted, teal = colors.HexColor('#232c27'), colors.HexColor('#526157'), colors.HexColor('#285f4c')
    book = BookPages()
    styles = {
        'body': ParagraphStyle('body', fontName='Kit', fontSize=11, leading=16, textColor=ink, spaceAfter=8),
        'small': ParagraphStyle('small', fontName='Kit', fontSize=8, leading=11, textColor=muted, spaceAfter=6),
        'lead': ParagraphStyle('lead', fontName='Kit', fontSize=12, leading=18, textColor=ink, backColor=colors.HexColor('#f1f6f1'),
                               borderPadding=8, leftIndent=9, rightIndent=9, spaceBefore=9, spaceAfter=13),
        'date': ParagraphStyle('date', fontName='KitBold', fontSize=10, leading=14, textColor=teal),
        'feature': ParagraphStyle('feature', fontName='KitBold', fontSize=21, leading=26, textColor=teal,
                                  spaceBefore=12, spaceAfter=10, keepWithNext=True),
        'quotation': ParagraphStyle('quotation', fontName='Kit', fontSize=14, leading=20, textColor=teal,
                                    leftIndent=18, rightIndent=14, spaceBefore=4, spaceAfter=6),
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
        if anchor.startswith(('chapter', 'plate', 'branchmap')) or anchor in {'story0', 'overview', 'archive'}:
            book.titles[anchor] = value
        mark = '<a name="' + anchor + '"/><onDraw name="bookPage" label="' + anchor + '"/>'
        return Paragraph(mark + escape(value), styles[style])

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

    cited = {}
    def reference_paragraph(section):
        # Для посилання на сам зв’язок покажіть документи, на яких він тримається.
        ids = section.get('claim_ids') or list(dict.fromkeys(cid for lid in section.get('link_ids', [])
                                                              for cid in indexes['L'][lid]['claim_ids']))
        destinations = {}
        for cid in ids:
            ident = indexes['C'][cid]['source_id']
            number, claims = cited.setdefault(ident, (len(cited) + 1, []))
            if cid not in claims:
                claims.append(cid)
            matching = [plate_anchor(number, i) for i, (_, _, figure, _, _) in enumerate(prepared[ident][2])
                        if cid in figure.get('claim_ids', [])]
            for dest in matching or ['note' + str(number)]:
                destinations[dest] = 'Д' + str(number)
        if destinations:
            paragraph = book.links(list(destinations.items()), styles['small'])
        else:
            markup = []
            for lid in section.get('link_ids', []):
                edge = indexes['L'][lid]
                names = ' і '.join(indexes['P'][pid]['display_name'] for pid in edge['person_ids'])
                markup.append(external_link(viewer_file + '#' + link_anchors[lid], 'Джерела · ' + names))
            if not markup:
                return
            paragraph = Paragraph(' '.join(markup), styles['small'])
        paragraph.proof_ids = ids
        return paragraph

    def references(section):
        paragraph = reference_paragraph(section)
        if paragraph is not None:
            story.append(paragraph)

    def prose(value, style='body'):
        for part in value.strip().split('\n\n'):
            if part.strip():
                add(part.strip(), style)

    def plate_anchor(number, index):
        return 'plate' + str(number) + ('-' + str(index + 1) if index else '')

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

    def tell(item):
        for part in story_passages(item):
            start = len(story)
            prose(part['text'])
            cid = part.get('quote_claim_id')
            if cid:
                add('«' + quotes[cid] + '»', 'quotation')
            references(part)
            if cid:
                sid = indexes['C'][cid]['source_id']
                for i, (_, _, figure, _, _) in enumerate(prepared[sid][2]):
                    if cid in figure['claim_ids']:
                        anchor = plate_anchor(cited[sid][0], i)
                        story.append(Paragraph(external_link('#' + anchor, 'Побачити цей запис'), styles['small']))
                        break
            if part.get('when'):
                date_cell = para(part['when'].strip(), 'date')
                episode = Table([[date_cell, story[start:]]], colWidths=[94, content_width-94],
                                splitInRow=1, hAlign='LEFT', spaceAfter=4)
                episode.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),
                                             ('LINEABOVE',(0,0),(-1,0),0.4,colors.HexColor('#cedbcf')),
                                             ('LEFTPADDING',(0,0),(0,0),0), ('TOPPADDING',(0,0),(-1,0),8)]))
                episode.episode_date = part['when']
                story[start:] = [episode]
            if 'illustration' in part:
                matches = [(path, fig) for cid in part.get('claim_ids', [])
                           for path, _, fig, _, _ in prepared[indexes['C'][cid]['source_id']][2]
                           if fig.get('view') == 'illustration' and fig['path'] == part['illustration']
                           and cid in fig.get('claim_ids', [])]
                if not matches:
                    raise ValueError('Ілюстрація епізоду потребує відповідного C і перевіреного зображення з view=illustration.')
                path, fig = matches[0]
                if not fig.get('caption', '').strip():
                    raise ValueError('Поясніть, кого або що показує ілюстрація епізоду.')
                pic = plate_image(path)
                pic.reader_alt = fig['caption']
                scale = min(content_width / pic.imageWidth, 185 / pic.imageHeight, 1)
                pic.drawWidth, pic.drawHeight = pic.imageWidth * scale, pic.imageHeight * scale
                labels = [para(fig['caption'], 'caption'), para(fig['row_locator'] + ' · ' + fig['locator'], 'small'),
                          para(fig['transcription'], 'body')]
                if fig.get('translation'):
                    labels.append(para(fig['translation'], 'body'))
                story.append(KeepTogether([pic, *labels]))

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
            events[event['person_id'], event['kind']].append((value, url or viewer_file + '#' + claim_anchors[cid]))
    for edge in marriages:
        for person in tree_people.intersection(edge['person_ids']):
            if (edge['id'], person) in dated_marriages:
                continue
            names = ', '.join(indexes['P'][p]['display_name'] for p in edge['person_ids'] if p != person)
            events[person, 'marriage'].append((names + ' · ' + STATUS[edge['status']] +
                                               ' · впевненість ' + LEVELS[edge['relationship_confidence']['level']], ''))
    tree = Tree(plan['root_person_id'], indexes['P'], links, events, STATUS, LEVELS, NATURES)

    content_width = A4[0] - 112
    def add_blocks(placement):
        counts = [(len(tree.cards), 'людей на дереві'), (tree.generations, 'поколінь на схемі'),
                  (stats['ancestors_supported_only'], 'предків із підтвердженим шляхом спорідненості')]
        for block in blocks:
            if block['placement'] == placement:
                story.extend(compose_block(block, counts, content_width, styles, reference_paragraph))

    if authored:
        overview = tree.overview(content_width, 410)
        story.append(anchored('Родинне дерево', 'h1', 'overview'))
        story.append(overview)
    else:
        styles['masthead'] = ParagraphStyle('masthead', fontName='KitBold', fontSize=27, leading=33,
                                            textColor=ink, spaceAfter=6)
        styles['mastmeta'] = ParagraphStyle('mastmeta', fontName='Kit', fontSize=10, leading=15,
                                            textColor=muted)
        heading = [para(plan['title'], 'masthead')]
        if plan.get('subtitle'):
            heading.append(para(plan['subtitle'], 'mastmeta'))
        heading.append(para(plan['snapshot_at'] + '   ·   ' + indexes['P'][plan['root_person_id']]['display_name'], 'mastmeta'))
        masthead = Table([[heading]], colWidths=[content_width], spaceAfter=8)
        masthead.setStyle(TableStyle([('LEFTPADDING',(0,0),(-1,-1),0), ('RIGHTPADDING',(0,0),(-1,-1),0),
                                      ('TOPPADDING',(0,0),(-1,-1),0), ('BOTTOMPADDING',(0,0),(-1,-1),4)]))
        masthead.family_heading = True
        story.append(masthead)
        prose(plan['summary'], 'lead')
        references(plan.get('summary_refs', {}))
        add_blocks('opening')
        chapters = {}
        for section in sections:
            chapters.setdefault(section.get('branch', '').strip(), []).append(section)
        if family_stories:
            opening = family_stories[0]
            story.append(anchored(opening['title'], 'feature' if opening is focus else 'h1', 'story0'))
            tell(opening)
            features = defaultdict(list)
            for episode in family_stories[1:]:
                features[episode.get('branch', '').strip()].append(episode)
            for branch, episodes in features.items():
                chapters[branch] = episodes + chapters.get(branch, [])
        if not any(block['kind'] == 'figures' for block in blocks):
            add(f'Людей на дереві — {len(tree.cards)}. Поколінь на схемі — {tree.generations}.', 'small')
        contents = [('Родинне дерево', 'overview')]
        chapter_ids = {branch: f'chapter{i}' for i, branch in enumerate(chapters)}
        for branch, items in chapters.items():
            contents.append((branch or items[0]['title'], chapter_ids[branch]))
        if prepared:
            contents.append(('Документи родини', 'archive'))
        has_guide = any(block['placement'] == 'guide' for block in blocks)
        if has_guide:
            story.append(PageBreak())
        add('Де знайти у книжці', 'h2')
        story.append(book.links([(dest, label) for label, dest in contents], styles['small']))
        add_blocks('guide')
        reader_tree = Tree(plan['root_person_id'], indexes['P'], links, events, STATUS, LEVELS, NATURES, compact=True)
        # За порогом читабельності імен схема отримує альбомний аркуш.
        wide_tree = min(content_width / reader_tree.width, 410 / reader_tree.height) * 16 < 8
        if wide_tree:
            story.append(NextPageTemplate('map-wide'))
        if wide_tree or not has_guide:
            story.append(PageBreak())
        story.append(anchored('Родинне дерево', 'h1', 'overview'))
        add('Почніть зліва. Кожна наступна колонка веде до старшого покоління. Пунктир показує, де спорідненість ще перевіряють.')
        map_width = landscape(A4)[0] - 80 if wide_tree else content_width
        overview = reader_tree.overview(map_width, 410)
        story.append(overview)
        story.append(Paragraph(external_link('tree.pdf', 'Відкрити велике дерево'), styles['small']))
        if wide_tree:
            if min(map_width / reader_tree.width, 410 / reader_tree.height) * 16 < 8:
                for i, panel in enumerate(tree_panels(plan['root_person_id'], links)):
                    stack, subset = [panel], []
                    while stack:
                        node = stack.pop()
                        subset.extend(parent.link for parent in node.parents)
                        stack.extend(node.parents)
                    diagram = Tree(panel.person_id, indexes['P'], subset, events, STATUS, LEVELS, NATURES, compact=True)
                    title = 'Родинна гілка · ' + indexes['P'][panel.person_id]['display_name']
                    heading = anchored(title, 'h1', 'branchmap' + str(i))
                    view = diagram.overview(map_width, 410)
                    heading.print_only = view.print_only = True
                    story.extend([PageBreak(), heading, view])
            story.extend([NextPageTemplate('text'), PageBreak()])
        add_blocks('chapters')
        for branch, items in chapters.items():
            if branch:
                story.append(anchored(branch, 'h1', chapter_ids[branch]))
            for i, section in enumerate(items):
                if not branch and i == 0:
                    story.append(anchored(section['title'], 'feature' if section is focus else 'h1', chapter_ids[branch]))
                else:
                    style = 'h2' if branch else 'h1'
                    add(section['title'], 'feature' if section is focus else style)
                tell(section)
        add_blocks('closing')
        if plan.get('challenge'):
            add('Що залишається відкритим', 'h2')
            prose(plan['challenge']['text'])
            references(plan['challenge'])
        if plan.get('closing'):
            add('Куди веде пошук', 'h2')
            prose(plan['closing'])
        elif not plan.get('challenge') and decision.get('next_action'):
            add('Куди веде пошук', 'h2')
            prose(decision['next_action'])

    def new_sheet(template):
        # Послідовні ілюстрації використовують один розрив між ними.
        if len(story) >= 2 and isinstance(story[-1], PageBreak) and isinstance(story[-2], NextPageTemplate):
            del story[-2:]
        story.extend([NextPageTemplate(template), PageBreak()])

    def figure_block(ident, path, detail_path, figure, exact_url, review, bookmark):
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
            title = para((figure.get('caption') or label) if raster == path else 'Збільшена частина кадру', 'h2')
            if bookmark and raster == path:
                title = anchored('Д' + str(cited[ident][0]) + '. ' + (figure.get('caption') or label), 'h2', bookmark)
            row = (figure.get('row_locator') or loc) if raster == path else figure['detail_caption']
            position = para(loc + ' · ' + row if figure.get('caption') and row != loc else row, 'caption')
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

    # Порядок першої згадки веде читача від розповіді до потрібного документа.
    for sid, (_, _, images, _, _) in prepared.items():
        if images:
            cited.setdefault(sid, (len(cited) + 1, []))
    if prepared:
        story.append(anchored('Документи родини', 'h1', 'archive'))
        for sid, (number, cids) in cited.items():
            source = indexes['S'][sid]
            viewer, general, images, item, original_url = prepared[sid]
            title = item.get('reader_title') or source['title']
            intro = anchored(f'Д{number}. {title}', 'h2', 'note' + str(number))
            rows_seen = {}
            for cid in cids:
                for url, locator in targets(cid) or [('', indexes['C'][cid]['locator'])]:
                    rows_seen[url, str(locator)] = None
            entries = [external_link(url, loc) if url else escape(loc) for url, loc in rows_seen]
            if not entries:
                entries.append(escape(str(source['locator'])))
            if not images and (viewer or original_url):
                entries.append(external_link(viewer or original_url, 'Відкрити документ'))
            excerpts = [para('«' + quotes[cid] + '»') for cid in cids if cid in quotes]
            notes = [intro, *excerpts, Paragraph(' · '.join(entries), styles['small'])]
            if images:
                notes.append(book.links([(plate_anchor(number, i), 'Переглянути зображення' if len(images) == 1
                                          else 'Кадр ' + str(i+1)) for i in range(len(images))], styles['small']))
            story.append(KeepTogether(notes))
        if not cited:
            story.append(Paragraph(external_link(viewer_file + '#evidence', 'Переглянути підстави родинних зв’язків'), styles['small']))
        for sid, (number, _) in cited.items():
            for i, (path, detail_path, figure, url, review) in enumerate(prepared[sid][2]):
                figure_block(sid, path, detail_path, figure, url, review, plate_anchor(number, i))
        if len(story) >= 2 and isinstance(story[-2], NextPageTemplate) and isinstance(story[-1], PageBreak):
            del story[-2:]
    reader_story = story
    story = []
    tree_stats = stats['ancestry']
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
        story.append(anchored('Покажчик джерел', 'h1', 'source-index'))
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
    if plan.get('changes'):
        add('Зміни від попереднього видання', 'h2')
        prose(plan['changes'])
    if decision:
        add(DECISIONS[decision['status']], 'h2')
        prose(decision['reason'])
    if decision.get('reopen_when'):
        prose(decision['reopen_when'])
    evidence_blocks = story
    story = reader_story
    credit = 'Дослідження підготовлено за допомогою genealogy-kit.'
    colophon = Paragraph(external_link(KIT_URL, credit) + ' · ' +
                         external_link(KIT_FEEDBACK_URL, 'Залишити відгук'), styles['small'])
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.pdf-', dir=output.parent))
    try:
        pdf = staging / 'report.pdf'
        doc = BaseDocTemplate(str(pdf), pagesize=A4, title=plan['title'], author='genealogy-kit')
        def footer(canvas, document):
            width, height = document.pageTemplate.pagesize
            if hasattr(canvas, 'setNamedCB'):
                canvas.setNamedCB('bookPage', book.record)
            else:
                canvas.bookPage = book.record
            canvas.setFillColor(colors.white)
            canvas.rect(0, 0, width, height, stroke=0, fill=1)
            canvas.setStrokeColor(colors.HexColor('#cad6ce'))
            canvas.line(50, 37, width-50, 37)
            canvas.setFont('Kit', 8)
            canvas.setFillColor(muted)
            label = plan['title']
            while canvas.stringWidth(label, 'Kit', 8) > width - 146:
                label = label[:max(1, len(label) * 4 // 5)].rstrip() + '…'
            canvas.drawString(50, 25, label)
            canvas.drawRightString(width - 50, 25, str(document.page))
        for name, size, side, vertical in [('text', A4, 50, 43), ('plate', A4, 24, 38),
                                           ('plate-wide', landscape(A4), 24, 38), ('map-wide', landscape(A4), 34, 42),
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
        render_html(staging / viewer_file, plan, story + [colophon], overview, tree, assets,
                    hypotheses, fan, indexes['C'], claim_anchors, link_anchors, evidence_blocks)
        tree.poster(staging / 'tree.pdf', plan['title'], plan['snapshot_at'], plan.get('subtitle'))
        if authored:
            for name, path in handoff.items():
                dest = staging / name
                dest.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(path, dest)
            check_reader_links(staging, local_references)
        else:
            story.append(colophon)
            doc.multiBuild([book, *story])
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
    parser.add_argument('plan', help='Опис джерел авторського видання або збережений план попередньої версії')
    parser.add_argument('output', help='Нова папка exports/<назва>')
    parser.add_argument('--font', required=True, type=Path, help='Локальний TTF із українськими літерами')
    parser.add_argument('--bold-font', type=Path)
    parser.add_argument('--tree', action='store_true', help='Сумісність із попереднім викликом. tree.pdf входить до кожного видання.')
    args = parser.parse_args()
    try:
        print(build(args.root, args.plan, args.output, args.font, args.bold_font))
    except (ValueError, OSError, KeyError, TypeError, ImportError) as error:
        parser.exit(1, str(error) + '\n')
