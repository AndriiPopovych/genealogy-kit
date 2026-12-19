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

    def __init__(self, root, people, links, events, status, levels, natures, *, compact=False):
        self.edges = []
        outgoing = defaultdict(list)
        incoming = defaultdict(list)
        for edge in links:
            child, parent = edge['roles']['child'], edge['roles']['parent']
            outgoing[child].append(edge)
            incoming[parent].append(edge)
        remaining = {key: len(edges) for key, edges in incoming.items()}
        depth = {root: 0}
        order = []
        branches = defaultdict(set)
        queue = deque([root])
        while queue:
            child = queue.popleft()
            order.append(child)
            for edge in outgoing[child]:
                parent = edge['roles']['parent']
                branches[parent].update({parent} if child == root else branches[child])
                depth[parent] = max(depth.get(parent, 0), depth[child] + 1)
                remaining[parent] -= 1
                if not remaining[parent]:
                    queue.append(parent)

        # Кожна картка займає місце в одній гілці. Додаткові шляхи ведуть до тієї самої картки.
        children = defaultdict(list)
        palette = [('#e7eee5', '#476851'), ('#f5eddf', '#896d41'),
                   ('#e8edf3', '#526981'), ('#f1e8ec', '#79576b')]
        colors = {pid: palette[i % len(palette)] for i, pid in enumerate(dict.fromkeys(
            edge['roles']['parent'] for edge in outgoing[root]))}
        self.cards = {}
        for person in order:
            lines = []
            def add(value, size=11, color=None, font='Kit', url=''):
                for segment in wrap(value, font, size, self.card_width - 26):
                    lines.append(Line(segment, size, color or ('#ffffff' if person == root else '#263c35'), font, url))
            add(people[person]['display_name'], 16, font='KitBold')
            if not compact:
                add(f'Покоління {depth[person]} · {person}', 10)
            ports = {}
            for edge in incoming[person]:
                child = edge['roles']['child']
                working = edge['status'] == 'accepted_working'
                ports[edge['id']] = len(lines)
                if compact:
                    nature = natures[edge.get('relationship_nature', 'unspecified')]
                    label = 'Ще перевіряємо' if working else 'Підтверджено джерелами'
                    add(label + ' · ' + nature, 10)
                    continue
                add('Дитина · ' + people[child]['display_name'] + ' · ' + edge['id'], 10)
                add(status[edge['status']], 11, '#81520c' if working else '#285a44', 'KitBold')
                add(natures[edge.get('relationship_nature', 'unspecified')] + ' · впевненість ' +
                    levels[edge['relationship_confidence']['level']], 10)
            for kind, label in [('birth', 'Народження'), ('death', 'Смерть'), ('marriage', 'Шлюб')]:
                entries = events.get((person, kind), [])
                for value, url in entries:
                    add(label + ' · ' + value, color='#d5f4e9' if person == root else '#126b69', url=url)
                if not compact and not entries and kind != 'marriage':
                    add(label + ' · дата невідома', 10)
            offsets = []
            y = 12
            for line in lines:
                y += line.size
                offsets.append(y)
                y += 4
            fill, stroke = '#214e42', '#214e42'
            if person != root:
                # Найглибший шлях зберігає спільного предка в старшій колонці.
                owner = max((e['roles']['child'] for e in incoming[person]), key=depth.get)
                children[owner].append(person)
                fill, stroke = (colors[next(iter(branches[person]))] if len(branches[person]) == 1
                                else ('#e6edef', '#496b75'))
            self.cards[person] = dict(lines=lines, offsets=offsets, height=y + 8, ports=ports,
                                      fill=fill, stroke=stroke, x=4 + depth[person]*(self.card_width+self.gap))

        gutter = 28
        spans = {}
        for person in reversed(order):
            parents = children[person]
            spans[person] = max(self.cards[person]['height'],
                                sum(spans[p] for p in parents) + gutter * (len(parents)-1))
        bypasses = sum(depth[e['roles']['parent']] > depth[e['roles']['child']] + 1 for e in links)
        top = {root: 36 + bypasses * 8}
        for person in order:
            center = top[person] + spans[person] / 2
            card = self.cards[person]
            card['y'] = center - card['height'] / 2
            parents = children[person]
            y = center - (sum(spans[p] for p in parents) + gutter * (len(parents)-1)) / 2
            for parent in parents:
                top[parent] = y
                y += spans[parent] + gutter
        self.generations = max(depth.values()) + 1
        self.height = top[root] + spans[root] + 4
        self.width = self.generations * (self.card_width + self.gap) - self.gap + 8
        track = 29
        for child in order:
            card = self.cards[child]
            for i, edge in enumerate(outgoing[child]):
                target = self.cards[edge['roles']['parent']]
                x = card['x'] + self.card_width
                y = card['y'] + card['height']/2
                px = target['x']
                py = target['y'] + target['offsets'][target['ports'][edge['id']]] - 4
                # Окремі доріжки в проміжку між колонками. Довгі переходи обходять картки згори.
                lane = x + self.gap * (0.28 + 0.44*(i+1)/(len(outgoing[child])+1))
                points = [(x, y), (lane, y)]
                if px - x > self.gap:
                    points.extend([(lane, track), (px-18, track), (px-18, py)])
                    track += 8
                else:
                    points.append((lane, py))
                points.append((px, py))
                self.edges.append((points, edge['status'] == 'accepted_working'))

    def headings(self):
        for level in range(self.generations):
            labels = ['Початкова особа', 'Батьківське покоління', 'Покоління дідів і бабусь']
            label = labels[level] if level < len(labels) else f'Покоління {level}'
            yield 4 + level * (self.card_width + self.gap), label

    def paint(self, canvas, links=True):
        h = self.height
        canvas.setFillColor(HexColor('#284f43'))
        canvas.setFont('KitBold', 12)
        for x, label in self.headings():
            canvas.drawString(x, h-17, label)
        for points, working in self.edges:
            canvas.setStrokeColor(HexColor('#926620' if working else '#397766'))
            canvas.setDash([4, 3] if working else [])
            canvas.lines([(x, h-y, px, h-py) for (x, y), (px, py) in zip(points, points[1:])])
        canvas.setDash([])
        for card in self.cards.values():
            x, y = card['x'], h-card['y']
            canvas.setFillColor(HexColor(card['fill']))
            canvas.setStrokeColor(HexColor(card['stroke']))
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
        canvas.drawString(36, height-header_height+14, 'Покоління читаються зліва направо. Тло розрізняє гілки. Суцільна лінія — обґрунтований зв’язок, пунктир — робочий.')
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

    def svg(self):
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" role="group" aria-label="Родинне дерево">']
        for x, label in self.headings():
            out.append(f'<text x="{x}" y="17" fill="#284f43" font-family="Arial,sans-serif" font-size="12" font-weight="700">{label}</text>')
        for points, working in self.edges:
            dash = ' stroke-dasharray="4 3"' if working else ''
            color = "#926620" if working else "#397766"
            coords = " ".join(f"{x},{y}" for x, y in points)
            out.append(f'<polyline points="{coords}" fill="none" stroke="{color}"{dash}/>')
        for card in self.cards.values():
            x, y = card['x'], card['y']
            out.append(f'<rect x="{x}" y="{y}" width="{self.card_width}" height="{card["height"]}" rx="5" fill="{card["fill"]}" stroke="{card["stroke"]}"/>')
            for label, offset in zip(card['lines'], card['offsets']):
                weight = 700 if label.font == 'KitBold' else 400
                markup = f'<text x="{x+12}" y="{y+offset}" font-family="Arial,sans-serif" font-size="{label.size}" font-weight="{weight}" fill="{label.color}">{escape(label.text)}</text>'
                if label.url:
                    markup = f'<a href="{escape(label.url, quote=True)}">{markup}</a>'
                out.append(markup)
        return ''.join(out) + '</svg>'
