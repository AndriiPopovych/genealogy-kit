"""Одна схема для оглядової ілюстрації, великого PDF і локальної HTML-сторінки."""
from collections import defaultdict, deque
from dataclasses import dataclass
from html import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A3, landscape
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Flowable


@dataclass
class Line:
    text: str
    size: int
    color: str
    font: str = 'Kit'
    url: str = ''


def wrap(text, font, size, width):
    from reportlab.lib.utils import simpleSplit
    lines = []
    for line in simpleSplit(text, font, size, width):
        # Розбиваємо також довгі слова, які simpleSplit залишає цілими.
        part = ''
        for char in line:
            if part and stringWidth(part + char, font, size) > width:
                lines.append(part)
                part = ''
            part += char
        lines.append(part)
    return lines


class Tree:
    card_width = 248
    gap = 72

    def __init__(self, root, people, links, events, status, levels, natures):
        self.edges = []
        outgoing = defaultdict(list)
        incoming = defaultdict(int)
        for edge in links:
            child, parent = edge['roles']['child'], edge['roles']['parent']
            outgoing[child].append(edge)
            incoming[parent] += 1
        depth = {root: 0}
        queue = deque([root])
        columns = defaultdict(list)
        self.cards = {}
        while queue:
            child = queue.popleft()
            columns[depth[child]].append(child)
            lines = []
            def add(value, size=11, color='#344943', font='Kit', url=''):
                for segment in wrap(value, font, size, self.card_width - 24):
                    lines.append(Line(segment, size, color, font, url))
            add(people[child]['display_name'], 16, '#173d35', 'KitBold')
            name_lines = len(lines)
            add(f'Покоління {depth[child]} · {child}', 10)
            for kind, label in [('birth', 'Народження'), ('death', 'Смерть'), ('marriage', 'Шлюб')]:
                entries = events.get((child, kind), [])
                for value, url in entries:
                    add(label + ' · ' + value, color='#126b69', url=url)
                if not entries and kind != 'marriage':
                    add(label + ' · дата невідома', color='#53675f')
            ports = []
            for edge in outgoing[child]:
                parent = edge['roles']['parent']
                working = edge['status'] == 'accepted_working'
                ports.append((parent, len(lines), working))
                add(edge['id'] + ' · ' + people[parent]['display_name'] + ' · ' + status[edge['status']], 10, '#764e14' if working else '#355c4e', 'KitBold')
                add(natures[edge.get('relationship_nature', 'unspecified')] + ' · впевненість ' +
                    levels[edge['relationship_confidence']['level']], 10)
                depth[parent] = max(depth.get(parent, 0), depth[child] + 1)
                incoming[parent] -= 1
                if not incoming[parent]:
                    queue.append(parent)
            offsets = []
            y = 12
            for line in lines:
                y += line.size
                offsets.append(y)
                y += 5
            self.cards[child] = dict(lines=lines, name_lines=name_lines, offsets=offsets, height=y + 8, ports=ports)
        heights = [sum(self.cards[key]['height'] + 16 for key in ids) - 16 for ids in columns.values()]
        skipped = sum(depth[edge['roles']['parent']] > depth[edge['roles']['child']] + 1 for edge in links)
        track_space = skipped * 8
        content_height = max(heights) + 8
        self.height = content_height + track_space
        self.width = len(columns) * (self.card_width + self.gap) - self.gap + 8
        for level, ids in columns.items():
            y = track_space + (content_height - heights[level]) / 2
            for key in ids:
                card = self.cards[key]
                card.update(x=4 + level * (self.card_width + self.gap), y=y)
                y += card['height'] + 16
        track = 4
        for card in self.cards.values():
            for parent, i, working in card['ports']:
                target = self.cards[parent]
                x, y = card['x'] + self.card_width, card['y'] + card['offsets'][i] - 4
                px, py = target['x'], target['y'] + 18
                points = [(x, y)]
                if px - x > self.gap:
                    points.extend([(x+18, y), (x+18, track), (px-18, track), (px-18, py)])
                    track += 8
                points.append((px, py))
                self.edges.append((points, working))

    def paint(self, canvas, links=True):
        h = self.height
        for points, working in self.edges:
            canvas.setStrokeColor(HexColor('#926620' if working else '#397766'))
            canvas.setDash([4, 3] if working else [])
            canvas.lines([(x, h-y, px, h-py) for (x, y), (px, py) in zip(points, points[1:])])
        canvas.setDash([])
        for card in self.cards.values():
            x, y = card['x'], h-card['y']
            canvas.setFillColor(HexColor('#f2f6f2'))
            canvas.setStrokeColor(HexColor('#709186'))
            canvas.roundRect(x, y-card['height'], self.card_width, card['height'], 5, fill=1)
            for label, offset in zip(card['lines'], card['offsets']):
                canvas.setFont(label.font, label.size)
                canvas.setFillColor(HexColor(label.color))
                canvas.drawString(x+12, y-offset, label.text)
                if links and label.url:
                    canvas.linkURL(label.url, (x+12, y-offset-3, x+self.card_width-12, y-offset+label.size), relative=1)

    def overview(self, width, height):
        tree = self
        scale = min(width / self.width, height / self.height, 1)
        class Overview(Flowable):
            def draw(self):
                self.canv.saveState()
                self.canv.scale(scale, scale)
                tree.paint(self.canv, links=False)
                self.canv.restoreState()
        view = Overview()
        view.width, view.height = self.width * scale, self.height * scale
        view.hAlign = 'CENTER'
        return view

    def poster(self, path, title, snapshot, subtitle=None):
        width, height = landscape(A3)
        width = max(width, self.width + 72)
        heading = wrap(title.replace('\n', ' · '), 'KitBold', 25, width-72)
        if subtitle:
            heading.extend(wrap(subtitle, 'KitBold', 25, width-72))
        header_height = 84 + len(heading)*31
        height = max(height, self.height + header_height + 44)
        # /UserUnit збільшує фізичний формат для дуже великих схем.
        from reportlab.pdfbase.pdfdoc import PDFnumber
        unit = max(1, width / 14000, height / 14000)
        canvas = Canvas(str(path), pagesize=(width/unit, height/unit), pdfVersion=(1, 6))
        canvas.setTitle('Родинне дерево · ' + title)
        canvas.scale(1/unit, 1/unit)
        canvas.setFillColor(HexColor('#173d35'))
        canvas.setFont('Kit', 12)
        canvas.drawString(36, height-34, 'РОДИННЕ ДЕРЕВО   /   ' + snapshot)
        canvas.setFont('KitBold', 25)
        for i, line in enumerate(heading):
            canvas.drawString(36, height-72-i*31, line)
        canvas.setFont('Kit', 12)
        canvas.drawString(36, height-header_height+14, 'Від молодших ліворуч до старших праворуч. Пунктир позначає робочий зв’язок. Натисніть на дату, щоб переглянути її джерело.')
        scale = min(1.8, (width-72)/self.width, (height-header_height-44)/self.height)
        canvas.translate((width-self.width*scale)/2, (height-header_height-self.height*scale)/2)
        canvas.scale(scale, scale)
        self.paint(canvas)
        canvas.showPage()
        if unit > 1:
            page = canvas._doc.Pages.pages[-1]
            page.__NoDefault__ = list(page.__NoDefault__) + ['UserUnit']
            page.UserUnit = PDFnumber(unit)
        canvas.save()

    def svg(self, profile_ids=None):
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" role="group" aria-label="Родинне дерево">']
        for points, working in self.edges:
            dash = ' stroke-dasharray="4 3"' if working else ''
            coords = " ".join(f"{x},{y}" for x, y in points)
            out.append(f'<polyline points="{coords}" fill="none" stroke="#577668"{dash}/>')
        for person, card in self.cards.items():
            x, y = card['x'], card['y']
            out.append(f'<rect x="{x}" y="{y}" width="{self.card_width}" height="{card["height"]}" rx="5" fill="#f2f6f2" stroke="#709186"/>')
            for i, (label, offset) in enumerate(zip(card['lines'], card['offsets'])):
                weight = 700 if label.font == 'KitBold' else 400
                markup = f'<text x="{x+12}" y="{y+offset}" font-family="Arial,sans-serif" font-size="{label.size}" font-weight="{weight}" fill="{label.color}">{escape(label.text)}</text>'
                if profile_ids and i < card['name_lines']:
                    markup = f'<a href="#{profile_ids[person]}" text-decoration="underline">{markup}</a>'
                elif label.url:
                    markup = f'<a href="{escape(label.url, quote=True)}">{markup}</a>'
                out.append(markup)
        return ''.join(out) + '</svg>'
