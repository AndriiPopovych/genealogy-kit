"""Перевіряє та комплектує готові авторські матеріали без втручання у верстку."""
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit


class LocalReferences(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.urls = []
        self.has_body = False

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        self.has_body |= tag == 'body'
        if attrs.get('id'):
            self.ids.add(attrs['id'])
        for key in ('href', 'src', 'poster'):
            if attrs.get(key):
                self.urls.append(attrs[key])


def manuscript_files(root, description, local_file):
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    if not isinstance(description, dict) or not all(isinstance(description.get(k), str) and
            description[k].strip() for k in ('html', 'pdf')):
        raise ValueError('Для авторського видання потрібні власні HTML та PDF.')
    html = local_file(root, description['html'])
    pdf = local_file(root, description['pdf'])
    if html.suffix.lower() != '.html' or pdf.suffix.lower() != '.pdf':
        raise ValueError('Перевірте типи файлів рукопису та наявність сторінок у PDF.')
    try:
        if not len(PdfReader(pdf).pages):
            raise ValueError('Авторський PDF не містить сторінок.')
    except PdfReadError as error:
        raise ValueError('Не вдалося прочитати авторський PDF.') from error
    references = LocalReferences()
    references.feed(html.read_text(encoding='utf-8-sig'))
    if not references.has_body:
        raise ValueError('HTML рукопису потребує повної сторінки з body.')
    files = {'index.html': html, 'report.pdf': pdf}
    media = description.get('media', [])
    if not isinstance(media, list) or not all(isinstance(name, str) for name in media):
        raise ValueError('Вкажіть media як список відносних шляхів.')
    for name in media:
        relative = Path(name)
        if (relative.parts[:1] != ('media',) or relative.as_posix() != name or name in files):
            raise ValueError('Для авторських вкладень укажіть окремі файли з папки media/ біля HTML.')
        files[name] = local_file(root, html.parent.relative_to(root) / relative)
    return files, references


def check_reader_links(folder, references):
    companion_path = (folder / 'materials.html').resolve()
    companion_page = LocalReferences()
    companion_page.feed(companion_path.read_text(encoding='utf-8'))
    targets = {(folder / 'index.html').resolve(): references.ids, companion_path: companion_page.ids}
    companion = False
    for value in references.urls:
        url = urlsplit(value)
        if url.scheme or url.netloc:
            continue
        path = (folder / unquote(url.path or 'index.html')).resolve()
        if not path.is_relative_to(folder.resolve()) or not path.is_file():
            raise ValueError('У рукописі недоступний локальний файл: ' + value)
        companion |= path == companion_path
        if path in targets and url.fragment and unquote(url.fragment) not in targets[path]:
            raise ValueError('У рукописі відсутня ціль переходу: ' + value)
    if not companion:
        raise ValueError('Дайте читачеві посилання на materials.html з інтерактивним деревом і джерелами.')
