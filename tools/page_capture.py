#!/usr/bin/env python3
"""Фіксація вебсторінок, які не віддають скан: URL + повний знімок + текстовий зріз + зображення, які показала сама сторінка + SHA-256.

Використання:
  python3 tools/page_capture.py capture targets.jsonl [OUT] [--profiles profiles.json] [--pause 20,30]
  python3 tools/page_capture.py confirm OUT/<host>/<slug> --as captured|zero --by owner --note "<що видно>"
  python3 tools/page_capture.py index [OUT]                    # покажчик із capture.json (зі стовпцями marker і confirmed_by), не вручну

Де лежать знімки. OUT за замовчуванням — working/web (або змінна PAGE_CAPTURE_OUT); папка сторінки —
OUT/<host>/<slug>/. Знімок сторінки — похідний робочий матеріал, як і інші файли working/. До originals/
він потрапляє лише тоді, коли стає зареєстрованим джерелом S: координатор при прийманні копіює папку
до originals/<S-id>/web/<slug>/, звіряє SHA-256 і вносить files[] (AGENTS.md: «Приймання — копіювання
та звірка хешів»). Сам інструмент в originals/ не пише.

targets.jsonl: один рядок {"url": ..., "slug": ..., "kind": "record|search|viewer|catalog", "supports": "Q/S/SEARCH",
  "expect": "<текст, що має бути на сторінці, напр. ID запису>", "zero_text": "<речення сайту «нічого не знайдено»>"}.
  expect і zero_text необов’язкові. Конкретна ознака замінює відповідний шаблон профілю.
URL у метаданих подано без параметрів пошуку й фрагмента. Видимий текст, фото, шлях URL і заголовок
можуть містити приватні дані. Зберігайте знімки лише локально й перевіряйте їх перед передаванням.
Не передавайте паролі, ключі, токени чи одноразові посилання. Використовуйте лише дозволені ресурси.
profiles.json: {"<домен>": {"success": "<regex>", "zero": "<regex>", "challenge": "<regex>", "image_src": "<regex>"}}.

Стан кожної сторінки визначається лише за явною позитивною ознакою, у такому порядку:
  challenge    — HTTP 401/403/429 завжди; слово перевірки (challenge) у тексті — лише коли немає ознаки успіху;
  captured     — є ознака успіху: спершу expect адреси, за його відсутності success профілю (напр. ID запису на екрані). Явна ознака
                 успіху переважає слово перевірки в тексті (напр. значок reCAPTCHA під карткою запису);
  zero         — є відоме речення сайту «нічого не знайдено» (zero профілю або zero_text адреси) і немає
                 слова перевірки: «нічого не знайдено» за перевіркою не є нульовим результатом;
  needs_review — сторінка завантажилась, але ознаки немає (зокрема без профілю). page.png і page.txt
                 зберігаються для перегляду, але сторінка НЕ вважається зафіксованою, доки власник не
                 підтвердить її командою confirm (marker=owner; рядок State: у page.txt теж оновлюється).
                 Повторний capture таку сторінку пропускає, щоб не переписати page.png до перегляду;
                 для нової спроби задайте інший slug. Якщо для адреси ознаку успіху задано (профіль або
                 expect), а її немає, це рахується як невдача для --max-strikes;
  error        — HTTP-помилка або порожня/недовантажена сторінка (вона не є негативом).
Для challenge зберігаємо challenge.png як доказ перешкоди, page.png не пишемо. Коли повторний capture
зберігає сторінку (captured, zero чи needs_review), старий challenge.png видаляється, а SHA256SUMS.txt і
покажчик його вже не містять.
Довжина тексту ніколи не є ознакою успіху.
Інструмент не розв'язує CAPTCHA, не підміняє User-Agent, не конструює закритих адрес і бере лише зображення,
які сама сторінка показала в <img>. Після challenge чекає --block-wait; після --max-strikes невдач поспіль зупиняється.
Без --cdp працює headless без входу (лише для відкритих сайтів). З --cdp відкриває власну вкладку у вже
запущеному браузері користувача і закриває її після роботи.
"""
import argparse, datetime, hashlib, json, os, random, re, sys, tempfile, time
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_OUT = os.path.join('working', 'web')
SAVED = ('captured', 'zero', 'needs_review')  # стани, для яких пишемо page.png/page.txt
DEFAULT_CHALLENGE = r'captcha|hcaptcha|recaptcha|капч|не робот|not a robot|security check|проверка безопасности|pardon our interruption|access denied'
TOOL = 'tools/page_capture.py'


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def public_url(url):
    parts = urlsplit(url)
    if (parts.scheme not in ('http', 'https') or not parts.hostname
            or parts.username is not None or parts.password is not None
            or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.-]*', parts.hostname)
            or any(ord(c) <= 32 or c == chr(92) for c in url)):
        raise ValueError('Потрібна адреса HTTP(S) без облікових даних.')
    return parts._replace(query='', fragment='').geturl()


def cache_key(target, profile, signed_in=False):
    fields = {k: target.get(k) for k in ('url', 'expect', 'zero_text', 'supports', 'kind')}
    data = json.dumps([fields, profile, bool(signed_in)], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


def inventory(folder):
    lines = []
    for entry in sorted(Path(folder).iterdir()):
        if entry.is_symlink() or not entry.is_file():
            raise ValueError('Недопустимий файл у теці знімка.')
        if entry.name != 'SHA256SUMS.txt':
            lines.append(f'{sha(entry)}  {entry.name}\n')
    return ''.join(lines)


def write_sums(folder):
    (Path(folder) / 'SHA256SUMS.txt').write_text(inventory(folder), encoding='utf-8')


def verified(folder):
    folder = Path(folder)
    expected = inventory(folder)
    sums = folder / 'SHA256SUMS.txt'
    return sums.is_file() and expected == sums.read_text(encoding='utf-8')


def save_meta(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def profile_for(url, profiles):
    host = urlsplit(url).hostname or ''
    for dom, p in profiles.items():
        if host == dom or host.endswith('.' + dom):
            return p
    return {}


def out_root(arg=None):
    """Корінь знімків: аргумент, далі PAGE_CAPTURE_OUT, далі working/web."""
    return arg or os.environ.get('PAGE_CAPTURE_OUT') or DEFAULT_OUT


def markers(prof, t=None):
    """Ознаки адреси мають пріоритет. ID 42 не збігається з ID 420."""
    def pattern(key, fallback):
        literal = (t or {}).get(key)
        if not literal:
            return [prof[fallback]] if prof.get(fallback) else []
        if not isinstance(literal, str) or not literal.strip():
            raise ValueError('Порожня ознака.')
        return [r'(?<!\w)' + re.escape(literal.strip()) + r'(?!\w)']
    return pattern('expect', 'success'), pattern('zero_text', 'zero')


def classify(code, text, prof, t=None):
    """Повертає (state, marker). marker: profile | expect | zero_text | none.

    HTTP 401/403/429 — завжди challenge. Явна ознака успіху переважає слово перевірки в тексті;
    речення «нічого не знайдено» — ні: нуль на сторінці зі словом перевірки лишається challenge."""
    low = text.lower()
    if code in (401, 403, 429):
        return 'challenge', 'none'
    if code is None or code >= 400 or not text.strip():
        return 'error', 'none'
    t = t or {}
    walled = bool(re.search(prof.get('challenge', DEFAULT_CHALLENGE), low, re.I))
    success, zero = markers(prof, t)
    empty = zero and re.search(zero[0], text, re.I)
    if success and re.search(success[0], text, re.I):
        if empty:
            return ('challenge' if walled else 'needs_review'), 'none'
        return 'captured', 'expect' if t.get('expect') else 'profile'
    if walled:
        return 'challenge', 'none'
    if empty:
        return 'zero', 'zero_text' if t.get('zero_text') else 'profile'
    return 'needs_review', 'none'  # є текст, але немає явної ознаки: лише людина вирішує


def capture_one(page, ctx, t, root, prof, signed_in, settle=30):
    url, slug = t['url'], t['slug']
    address = public_url(url)
    if not isinstance(slug, str) or not re.fullmatch('[A-Za-z0-9_-][A-Za-z0-9_.-]{0,119}', slug):
        raise ValueError('Неприпустима назва знімка.')
    parent = Path(root).resolve() / urlsplit(url).hostname
    folder = parent / slug
    if parent.is_symlink() or folder.is_symlink():
        raise ValueError('Символічне посилання замість теки.')
    meta_path = folder / 'capture.json'
    key = cache_key(t, prof, signed_in)
    retry = folder.exists()
    if retry:
        if not verified(folder):
            raise ValueError('Файли змінилися. Виберіть іншу назву знімка.')
        old = json.loads(meta_path.read_text(encoding='utf-8'))
        if old.get('key') != key:
            raise ValueError('Змінилася адреса, режим доступу або ознака. Виберіть іншу назву знімка.')
        if old.get('state') in SAVED:
            if not all((folder / name).is_file() for name in ('page.png', 'page.txt')):
                raise ValueError('Неповний знімок.')
            return dict(old, skipped=True)
        if old.get('state') not in ('challenge', 'error') or any(
                f.name not in ('capture.json', 'SHA256SUMS.txt', 'challenge.png') for f in folder.iterdir()):
            raise ValueError('Невідомий вміст теки. Виберіть іншу назву знімка.')
        before = sha(folder / 'SHA256SUMS.txt')
    parent.mkdir(parents=True, exist_ok=True)
    # До завершення запису попередня спроба доступна без змін.
    with tempfile.TemporaryDirectory(prefix='.capture-', dir=parent) as temp:
        stage = Path(temp) / 'new'
        stage.mkdir()
        result = record_page(page, ctx, t, stage, prof, signed_in, settle, key, address)
        prior = Path(temp) / 'previous'
        if retry:
            if folder.is_symlink() or not verified(folder) or sha(folder / 'SHA256SUMS.txt') != before:
                raise ValueError('Під час запиту стан попередньої копії змінився.')
            folder.rename(prior)
        try:
            stage.rename(folder)
        except OSError:
            if retry:
                prior.rename(folder)
            raise
        return result


def record_page(page, ctx, t, folder, prof, signed_in, settle, key, address):
    url = t['url']
    meta_path = folder / 'capture.json'
    when = now()
    resp = page.goto(url, wait_until='load', timeout=90000)
    code = resp.status if resp else None
    succ, zero = markers(prof, t)
    # Чекаємо на ознаки успіху/нуля; слово перевірки не обриває очікування, бо ознака успіху його переважає.
    pat = '|'.join(f'(?:{x})' for x in (succ + zero or ([prof['challenge']] if prof.get('challenge') else [])))
    if pat:
        try:
            page.wait_for_function('(p)=>new RegExp(p,"i").test(document.body.innerText)', arg=pat, timeout=int(settle * 1000))
        except Exception:
            pass
    page.wait_for_timeout(250)
    text = page.evaluate('document.body ? document.body.innerText : ""')
    state, marker = classify(code, text, prof, t)
    meta = dict(url=address, key=key, final_url=public_url(page.url), title=page.title(), http_status=code, captured_utc=when, state=state,
                kind=t.get('kind'), supports=t.get('supports'), tool=TOOL, signed_in=signed_in,
                marker=marker, expect=t.get('expect'), zero_text=t.get('zero_text'), images=[])
    if state == 'challenge':
        page.screenshot(path=os.path.join(folder, 'challenge.png'), full_page=False)
    elif state in SAVED:
        page.screenshot(path=os.path.join(folder, 'page.png'), full_page=True)
        hdr = f"URL: {address}\nFinal URL: {public_url(page.url)}\nTitle: {meta['title']}\nHTTP: {code}\nCaptured (UTC): {when}\nState: {state}\n" + '=' * 60 + '\n'
        (folder / 'page.txt').write_text(hdr + text, encoding='utf-8')
        rx = prof.get('image_src')
        if rx:
            seen = []
            for src in page.evaluate('[...document.images].map(i=>i.src)'):
                if (urlsplit(src).scheme in ('http', 'https') and urlsplit(src).netloc == urlsplit(page.url).netloc
                        and re.search(rx, src) and src not in seen):
                    seen.append(src)
            for i, src in enumerate(seen, 1):
                r = ctx.request.get(src, timeout=60000, max_redirects=0)
                ctype = r.headers.get('content-type', '')
                if r.ok and ctype.startswith('image/') and len(r.body()) > 1000:
                    ext = '.png' if 'png' in ctype else '.jpg'
                    fn = f'image-{i:02d}{ext}'
                    (folder / fn).write_bytes(r.body())
                    meta['images'].append(dict(file=fn, src=public_url(src), content_type=ctype))
                else:
                    meta['images'].append(dict(file=None, src=public_url(src), not_served=f'http {r.status} {ctype}'))
    save_meta(meta_path, meta)
    write_sums(folder)
    return meta


def run_capture(a):
    from playwright.sync_api import sync_playwright
    profiles = json.loads(Path(a.profiles).read_text(encoding='utf-8')) if a.profiles else {}
    targets = [json.loads(l) for l in Path(a.targets).read_text(encoding='utf-8').splitlines() if l.strip()]
    if a.cdp and not re.fullmatch(r'http://(?:127[.]0[.]0[.]1|localhost):[0-9]+', a.cdp):
        raise ValueError('Для підключення потрібен локальний браузер.')
    if a.settle <= 0 or a.max_strikes < 1:
        raise ValueError('Потрібні додатні обмеження.')
    lo, hi = (float(x) for x in a.pause.split(','))
    strikes = 0
    failed = False
    with sync_playwright() as p:
        if a.cdp:
            browser = p.chromium.connect_over_cdp(a.cdp)
            ctx = browser.contexts[0]
        else:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={'width': 1280, 'height': 900})
        page = ctx.new_page()
        try:
            for n, t in enumerate(targets):
                prof = profile_for(t['url'], profiles)
                try:
                    r = capture_one(page, ctx, t, out_root(a.out), prof, bool(a.cdp), a.settle)
                except Exception as e:
                    r = dict(url=None, state='error', note=type(e).__name__, captured_utc=now())
                failed |= r['state'] == 'error' and 'http_status' not in r
                print(json.dumps({k: r.get(k) for k in ('url', 'state', 'http_status', 'skipped', 'note')}, ensure_ascii=False), flush=True)
                if r.get('skipped'):
                    continue
                expected = bool(markers(prof, t)[0])
                if r['state'] in ('challenge', 'error') or (r['state'] == 'needs_review' and expected):
                    strikes += 1  # очікувана ознака не з'явилася: можлива нерозпізнана перевірка
                elif r['state'] in ('captured', 'zero'):
                    strikes = 0  # needs_review без заданої ознаки: сайт відповів, лічильник не змінюється
                if strikes >= a.max_strikes:
                    print(f'STOP: {strikes} failures in a row; re-probe later, do not loop', flush=True)
                    return 3
                if r['state'] == 'challenge':
                    print('challenge: the owner passes it by hand in their own tab; waiting', a.block_wait, 's', flush=True)
                    time.sleep(a.block_wait)
                elif n + 1 < len(targets):
                    time.sleep(random.uniform(lo, hi))
        finally:
            page.close()
            if not a.cdp:
                browser.close()
    return 2 if failed else 0


def run_confirm(a):
    """Власник підтверджує needs_review-сторінку після перегляду page.png; лише так без ознаки стан стає captured/zero."""
    meta_path = os.path.join(a.folder, 'capture.json')
    if not verified(a.folder):
        print('Контрольні суми не збігаються.', file=sys.stderr)
        return 2
    m = json.loads(Path(meta_path).read_text(encoding='utf-8'))
    if m.get('state') != 'needs_review':
        print(f"refused: state is {m.get('state')}, only needs_review can be confirmed", file=sys.stderr)
        return 2
    if not os.path.exists(os.path.join(a.folder, 'page.png')):
        print('refused: no page.png to review', file=sys.stderr)
        return 2
    if not a.note or not a.note.strip():
        print('refused: --note must say what the reviewer saw (a record id, or the no-results sentence)', file=sys.stderr)
        return 2
    m.update(state=a.state, marker='owner', confirmed_by=a.by, confirmed_utc=now(), confirm_note=a.note.strip())
    txt = os.path.join(a.folder, 'page.txt')
    if os.path.exists(txt):
        # Заголовок page.txt має показувати той самий стан, що й capture.json; текст сторінки не змінюється.
        with open(txt, encoding='utf-8') as f:
            body = f.read()
        head, sep, rest = body.partition('=' * 60 + '\n')
        line = f"State: {a.state} (needs_review confirmed by {a.by} at {m['confirmed_utc']}: {' '.join(m['confirm_note'].split())})"
        head = re.sub(r'(?m)^State: .*$', lambda _: line, head, count=1)
        with open(txt, 'w', encoding='utf-8') as f:
            f.write(head + sep + rest)
    save_meta(meta_path, m)
    write_sums(a.folder)
    print(json.dumps({k: m.get(k) for k in ('url', 'state', 'marker', 'confirmed_by')}, ensure_ascii=False))
    return 0


def run_index(a):
    rows = []
    a.root = out_root(a.root)
    for dirpath, _, files in os.walk(a.root):
        if 'capture.json' in files:
            if not verified(dirpath):
                rows.append((None, 'invalid', None, None, None, os.path.relpath(dirpath, a.root), '', 'invalid'))
                continue
            m = json.loads((Path(dirpath) / 'capture.json').read_text(encoding='utf-8'))
            have = [x for x in ('page.png', 'page.txt', 'challenge.png') if x in files]
            ok = os.path.exists(os.path.join(dirpath, 'SHA256SUMS.txt'))
            rows.append((m.get('url'), m.get('state'), m.get('marker'), m.get('confirmed_by'), m.get('captured_utc'),
                         os.path.relpath(dirpath, a.root), '+'.join(have), 'sha' if ok else 'no-sha'))
        elif files and 'capture.json' not in files:
            rows.append((None, 'unknown', None, None, None, os.path.relpath(dirpath, a.root), '+'.join(sorted(files))[:60], ''))
    print('| url | state | marker | confirmed_by | captured_utc | folder | files | sums |\n|---|---|---|---|---|---|---|---|')
    for r in sorted(rows, key=lambda r: (r[1] or '', r[5])):
        print('| ' + ' | '.join('' if x is None else str(x) for x in r) + ' |')
    return 0


def parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('capture')
    c.add_argument('targets')
    c.add_argument('out', nargs='?', help='root for captures; default $PAGE_CAPTURE_OUT or working/web')
    c.add_argument('--profiles'); c.add_argument('--pause', default='20,30')
    c.add_argument('--block-wait', type=float, default=180); c.add_argument('--max-strikes', type=int, default=3)
    c.add_argument('--settle', type=float, default=30, help='seconds to wait for a success/zero/challenge marker')
    c.add_argument('--cdp', help='http://127.0.0.1:<port> of the owner-started browser; own tab only')
    f = sub.add_parser('confirm', help='owner confirms a needs_review page after looking at page.png')
    f.add_argument('folder'); f.add_argument('--as', dest='state', choices=('captured', 'zero'), required=True)
    f.add_argument('--by', default='owner'); f.add_argument('--note', required=True)
    i = sub.add_parser('index'); i.add_argument('root', nargs='?')
    return ap


def main(argv=None):
    a = parser().parse_args(argv)
    return {'capture': run_capture, 'confirm': run_confirm, 'index': run_index}[a.cmd](a)


if __name__ == '__main__':
    sys.exit(main())
