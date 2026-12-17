"""Локальний HTML із тих самих блоків, з яких зверстано PDF."""
from html import escape
from pathlib import Path
from xml.etree import ElementTree

from reportlab.platypus import Image, KeepTogether, Paragraph, Table


def paragraph_html(markup):
    # ReportLab і браузер мають різні назви атрибутів внутрішніх переходів.
    root = ElementTree.fromstring('<span>' + markup + '</span>')
    for node in root.iter():
        if node.tag == 'link':
            node.tag = 'a'
            node.attrib.pop('color', None)
        if 'name' in node.attrib:
            node.set('id', node.attrib.pop('name'))
    return ElementTree.tostring(root, encoding='unicode', method='html')


def render_html(path, plan, story, overview, tree, assets, hypotheses):
    def render(block):
        if block is overview:
            return '<button type="button" id="scale" aria-pressed="false">Збільшити дерево</button><div class="map" tabindex="0">' + tree.svg() + '</div>'
        if isinstance(block, Paragraph):
            style = block.style.name
            tag = {'masthead':'h1', 'title':'h1', 'h1':'h2', 'h2':'h3'}.get(style, 'p')
            return f'<{tag} class="{style}">' + paragraph_html(block.text) + f'</{tag}>'
        if isinstance(block, Image):
            return '<a href="' + assets[Path(block.filename)] + '"><img alt="Повний фрагмент документа, транскрипція нижче" src="' + assets[Path(block.filename)] + '"></a>'
        if isinstance(block, KeepTogether):
            return '<div class="group">' + ''.join(render(item) for item in block._content) + '</div>'
        if isinstance(block, Table):
            if getattr(block, 'family_heading', False):
                return '<header>' + ''.join(render(item) for item in block._cellvalues[0][0]) + '</header>'
            return '<div class="metrics">' + ''.join('<div>' + ''.join(render(item) for item in cell) + '</div>' for row in block._cellvalues for cell in row) + '</div>'
        return ''

    from family_focus import focus_html
    focus_style, focus = focus_html(getattr(overview, 'focus_data', None))
    body = ''.join(render(block) + (focus if block is overview else '') for block in story)
    cards = []
    for link, question, explanation, citations in hypotheses:
        item = escape(link['id'], quote=True)
        options = ''.join('<option>' + label + '</option>' for label in (
            'Приймаю як робочу версію', 'Не приймаю цю версію', 'Потрібно більше відомостей'))
        cards.append(f'<fieldset data-link="{item}"><legend>{escape(question)}</legend><p>{escape(explanation)}</p>'
                     + citations + '<label>Як пропонуєте продовжити?<select><option value="">Оберіть відповідь</option>'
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
    template = (Path(__file__).resolve().parents[1] / 'templates/family_edition.html').read_text(encoding='utf-8')
    from string import Template
    path.write_text(Template(template).substitute(title=escape(plan['title']), snapshot=escape(plan['snapshot_at']),
                    focus_style=focus_style,
                    body=body, form=form, choices_nav='<a href="#choices">Робочі версії</a>' if cards else ''), encoding='utf-8')
