"""Перехресні посилання у друкованому родинному виданні."""
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.platypus import IndexingFlowable, Paragraph, Table, TableStyle


BLOCK_TITLES = {
    'figures': 'Дослідження в цифрах', 'findings': 'Цікаве з дослідження',
    'reading': 'Як читати записи', 'branches': 'До кого веде кожна гілка',
    'places': 'Місця роду', 'relatives': 'Брати, сестри та інші родичі',
    'questions': 'Що ще можна дізнатися', 'updates': 'Що змінилося від попереднього видання',
}


def reader_blocks(plan):
    blocks = plan.get('reader_blocks', [])
    if not isinstance(blocks, list):
        raise ValueError('reader_blocks має бути списком блоків.')
    for block in blocks:
        if (not isinstance(block, dict) or block.get('kind') not in BLOCK_TITLES or
                block.get('placement') not in {'opening', 'guide', 'chapters', 'closing'}):
            raise ValueError('Для читацького блока вкажіть kind та placement.')
        rows = block.get('items', [])
        if not isinstance(rows, list) or bool(rows) != (block['kind'] != 'figures'):
            raise ValueError('Текстовий блок потребує items. Цифри беруться з перевіреного зрізу.')
        for row in rows:
            if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip() for k in ('label', 'text')):
                raise ValueError('Кожен рядок блока потребує label та text.')
            if block['kind'] in {'branches', 'relatives'} and not isinstance(row.get('aside', ''), str):
                raise ValueError('Додаткове пояснення у стовпці aside має бути текстом.')
    return blocks


def compose_block(block, counts, width, styles, reference):
    kind = block['kind']
    title = block.get('title') or BLOCK_TITLES[kind]
    output = [Paragraph(escape(title), styles['h2'])]
    if kind == 'figures':
        cells = [[Paragraph(str(n), styles['tile_value']), Paragraph(label, styles['small'])] for n, label in counts]
        table = Table([cells], colWidths=[width/len(cells)] * len(cells), spaceAfter=8)
        table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),colors.HexColor('#edf4ed')),
                                   ('INNERGRID',(0,0),(-1,-1),2,colors.white), ('VALIGN',(0,0),(-1,-1),'TOP'),
                                   ('TOPPADDING',(0,0),(-1,-1),6), ('LEFTPADDING',(0,0),(-1,-1),9)]))
        return output + [table]
    if kind in {'branches', 'relatives'}:
        headings = (['Гілка', 'Що розповіли записи', 'Де лишилося питання'] if kind == 'branches'
                    else ['Родич', 'Що розповіли записи', 'Ким доводиться родині'])
        rows = [[[Paragraph(escape(label), styles['caption'])] for label in headings]]
        for item in block['items']:
            refs = reference(item)
            rows.append([[Paragraph(escape(item['label']), styles['caption'])],
                         [Paragraph(escape(item['text']), styles['body']), refs],
                         [Paragraph(escape(item.get('aside', '')), styles['body'])]])
        table = Table(rows, colWidths=[width*.22, width*.40, width*.38], repeatRows=1, splitInRow=1, spaceAfter=8)
        table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#edf4ed')),
                                   ('LINEBELOW',(0,0),(-1,-1),.4,colors.HexColor('#d3ddd4')),
                                   ('VALIGN',(0,0),(-1,-1),'TOP'), ('TOPPADDING',(0,0),(-1,-1),5)]))
        table.guide_kind = kind
        return output + [table]
    for item in block['items']:
        output.append(Paragraph('<b>' + escape(item['label']) + '</b>  ' + escape(item['text']), styles['body']))
        output.append(reference(item))
    return output


class BookPages(IndexingFlowable):
    def __init__(self):
        super().__init__()
        self.current = {}
        self.previous = {}
        self.titles = {}

    def beforeBuild(self):
        self.previous, self.current = self.current, {}

    def isSatisfied(self):
        return self.previous == self.current

    def draw(self):
        pass

    def record(self, canvas, kind, anchor):
        self.current[anchor] = canvas.getPageNumber()
        if anchor in self.titles:
            canvas.addOutlineEntry(self.titles[anchor], anchor, level=0)

    def links(self, entries, style):
        def markup(pages):
            labels = []
            for anchor, title in entries:
                label = escape(title)
                if anchor in pages:
                    label += ', с. ' + str(pages[anchor])
                labels.append(f'<link href="#{anchor}" color="#285f4c">{label}</link>')
            return '   ·   '.join(labels)

        paragraph = PageLinks(markup({}), style)
        paragraph.print_markup = lambda: markup(self.previous)
        return paragraph


class PageLinks(Paragraph):
    def wrap(self, width, height):
        if hasattr(self, 'print_markup'):
            value = self.print_markup()
            if value != self.text:
                super().__init__(value, self.style)
        return super().wrap(width, height)
