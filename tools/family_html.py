"""Локальний HTML із тих самих блоків, з яких зверстано PDF."""
import json
import re
from collections import defaultdict
from html import escape
from pathlib import Path
from xml.etree import ElementTree

from reportlab.platypus import Image, KeepTogether, Paragraph, Table


def paragraph_html(markup):
    # ReportLab і браузер мають різні назви атрибутів внутрішніх переходів.
    markup = re.sub(r'<onDraw name="bookPage" label="[a-zA-Z0-9-]+"/>', '', markup)
    root = ElementTree.fromstring('<span>' + markup + '</span>')
    for node in root.iter():
        if node.tag == 'link':
            node.tag = 'a'
            node.attrib.pop('color', None)
        if 'name' in node.attrib:
            node.set('id', node.attrib.pop('name'))
    return ElementTree.tostring(root, encoding='unicode', method='html')


def render_html(path, plan, story, overview, tree, assets, hypotheses, fan, claims, claim_anchors, link_anchors, evidence_blocks):
    marks = defaultdict(list)
    figures = {}

    def collect(block):
        if isinstance(block, KeepTogether):
            for child in block._content:
                collect(child)
        if isinstance(block, Image) and getattr(block, 'regions', None):
            items = []
            for cid, box in block.regions:
                anchor = f"mark-{len(figures)}-{len(items)}"
                marks[cid].append(anchor)
                items.append((anchor, cid, box))
            figures[block] = items

    for block in story:
        collect(block)

    def proof_links(ids):
        return ' '.join(f'<a class="proof" href="#{anchor}">Показати на скані · {escape(str(claims[cid]["locator"]))}'
                        + (f' ({n})' if len(marks[cid]) > 1 else '') + '</a>'
                        for cid in ids for n, anchor in enumerate(marks[cid], 1))

    def scan(block):
        src = assets[Path(block.filename)]
        alt = escape(getattr(block, 'reader_alt', 'Повний фрагмент документа, транскрипція нижче'), quote=True)
        image = f'<img alt="{alt}" src="{src}">'
        if block not in figures:
            return f'<a href="{src}">{image}</a>'
        boxes, buttons = [], []
        ids = [cid for _, cid, _ in figures[block]]
        for index, (anchor, cid, (x, y, right, bottom)) in enumerate(figures[block]):
            part = f' ({ids[:index+1].count(cid)}/{ids.count(cid)})' if ids.count(cid) > 1 else ''
            style = f'left:{100*x}%;top:{100*y}%;width:{100*(right-x)}%;height:{100*(bottom-y)}%'
            boxes.append(f'<span class="region" id="{anchor}" style="{style}" aria-hidden="true"></span>')
            buttons.append(f'<button type="button" data-mark="{anchor}" aria-pressed="false">'
                           f'{escape(str(claims[cid]["locator"]))}{part}</button>')
        return ('<figure class="scan"><div class="scan-view"><a href="' + src + '">' + image +
                ''.join(boxes) + '</a></div><div class="closeup" hidden aria-hidden="true"></div>'
                '<div class="mark-controls">' + ''.join(buttons) +
                '<button type="button" data-mark="" aria-pressed="true">Без позначок</button></div>'
                '<figcaption aria-live="polite">Виберіть запис, щоб побачити його на скані.</figcaption></figure>')

    fan['claims'] = {cid: dict(text=claims[cid]['normalized_statement'], source=claims[cid]['source_id'],
                               anchor=anchor, marks=marks[cid]) for cid, anchor in claim_anchors.items()}
    fan['links'] = link_anchors

    def render(block):
        if getattr(block, 'print_only', False):
            return ''
        if block is overview:
            return ('<section id="fan" hidden></section>'
                    '<button type="button" id="scale" aria-pressed="false">Збільшити дерево</button><div class="map" tabindex="0">' + tree.svg() + '</div>')
        if isinstance(block, Paragraph):
            style = block.style.name
            tag = {'masthead':'h1', 'title':'h1', 'h1':'h2', 'feature':'h2', 'h2':'h3', 'quotation':'blockquote'}.get(style, 'p')
            return (f'<{tag} class="{style}">' + paragraph_html(block.text)
                    + proof_links(getattr(block, 'proof_ids', [])) + f'</{tag}>')
        if isinstance(block, Image):
            return scan(block)
        if isinstance(block, KeepTogether):
            return '<div class="group">' + ''.join(render(item) for item in block._content) + '</div>'
        if isinstance(block, Table):
            if getattr(block, 'guide_kind', None):
                head, *rows = block._cellvalues
                return ('<div class="branches" data-kind="' + block.guide_kind + '"><table><thead><tr>'
                        + ''.join('<th scope="col">' + ''.join(render(p) for p in cell) + '</th>' for cell in head)
                        + '</tr></thead><tbody>' + ''.join('<tr>' + ''.join('<td>' + ''.join(render(p) for p in cell)
                            + '</td>' for cell in row) + '</tr>' for row in rows) + '</tbody></table></div>')
            if getattr(block, 'episode_date', None):
                return ('<div class="episode"><div class="date">' + escape(block.episode_date) + '</div><div>'
                        + ''.join(render(item) for item in block._cellvalues[0][1]) + '</div></div>')
            if getattr(block, 'family_heading', False):
                return '<header>' + ''.join(render(item) for item in block._cellvalues[0][0]) + '</header>'
            return '<div class="metrics">' + ''.join('<div>' + ''.join(render(item) for item in cell) + '</div>' for row in block._cellvalues for cell in row) + '</div>'
        return ''

    body = ''.join(render(block) for block in story)
    if evidence_blocks:
        body += ('<details id="research-notes"><summary>Як перевіряли спорідненість і читали джерела</summary>'
                 + ''.join(render(block) for block in evidence_blocks) + '</details>')
    cards = []
    for link, question, explanation, citations in hypotheses:
        item = escape(link['id'], quote=True)
        options = ''.join('<option>' + label + '</option>' for label in (
            'Приймаю як робочу версію', 'Не приймаю цю версію', 'Потрібно більше відомостей'))
        cards.append(f'<fieldset data-link="{item}"><legend>{escape(question)}</legend><p>{escape(explanation)}</p>'
                     + citations + proof_links(link['claim_ids']) + '<label>Як пропонуєте продовжити?<select><option value="">Оберіть відповідь</option>'
                     + options + '</select></label><label>Що вплинуло на ваш вибір? <small>(за бажанням)</small>'
                     + '<textarea rows="2" placeholder="Наприклад, у родині пам’ятають інше ім’я"></textarea></label></fieldset>')
    form = ''
    if cards:
        form = ('<section id="choices"><h2>Яку версію перевіряти далі?</h2>'
                '<p>Прочитайте, що збігається і що викликає сумнів. Відкрийте документи під питанням. '
                'Робочу версію можна використати для подальшого пошуку. Її ще можна переглянути.</p>'
                '<p>Оберіть відповідь біля потрібних питань. Потім скопіюйте текст нижче й передайте агенту, '
                'який веде дослідження. Він звірить ваші відповіді з документами та пояснить рішення. '
                'Відповіді залишаються на цій сторінці до її закриття або оновлення.</p>'
                + ''.join(cards) + '<label>Текст для агента<textarea id="handoff" readonly rows="7"></textarea></label>'
                '<button type="button" id="copy" disabled>Скопіювати відповіді</button> <span role="status" id="feedback"></span></section>')
    templates = Path(__file__).resolve().parents[1] / 'templates'
    # JSON у неактивному блоці. Навіть імена із закривальним тегом лишаються даними.
    payload = json.dumps(fan, ensure_ascii=False, allow_nan=False).replace('<', r'\u003c')
    css = (templates / 'family_interactive.css').read_text(encoding='utf-8')
    js = (templates / 'family_interactive.js').read_text(encoding='utf-8')
    nav = '<a href="index.html">До розповіді</a> ' if path.name == 'materials.html' else ''
    if cards:
        nav += '<a href="#choices">Робочі версії</a> '
    path.write_text('<!doctype html><html lang="uk"><head><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width,initial-scale=1"><title>' +
                    escape(plan['title']) + '</title><style>' + css + '</style></head><body><nav>' + nav +
                    '<a href="report.pdf">Звіт у PDF</a> <a href="tree.pdf">Велике дерево</a> '
                    '<a href="#fan" id="fan-nav" hidden>Віялове дерево</a></nav><main data-snapshot="' +
                    escape(plan['snapshot_at'], quote=True) + '">' + body + form + '</main>'
                    '<script type="application/json" id="fan-data">' + payload + '</script>'
                    '<script>' + js + '</script></body></html>', encoding='utf-8')
