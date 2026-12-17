"""Профілі лише з полів, відібраних у локальне видання."""
from collections import defaultdict
from datetime import date
from html import escape
from pathlib import Path
from string import Template


KINDS = {'birth': 'Народження', 'marriage': 'Шлюб', 'death': 'Смерть'}


def check_privacy(plan, people):
    if plan['profiles'] is not True or plan.get('format_version') != 3:
        raise ValueError('Для профілів потрібні profiles: true та формат плану 3.')
    states = [person.get('living_status') for person in people]
    if any(state not in ('living', 'unknown', 'deceased') for state in states):
        raise ValueError('Перед створенням профілів перевірте living_status кожної особи.')
    if 'living' in states:
        raise ValueError('Профілі не включають живих людей. Підготуйте окремий історичний зріз.')
    if 'unknown' in states or plan['audience'] != 'owner':
        review = plan.get('privacy_review')
        if not isinstance(review, dict) or not all(isinstance(review.get(k), str) and review[k].strip()
                                                  for k in ('by', 'date', 'scope')):
            raise ValueError('Для цього видання з профілями потрібна перевірка privacy_review.')
        if date.fromisoformat(review['date']).isoformat() != review['date']:
            raise ValueError('Дата privacy_review має бути YYYY-MM-DD.')


def check_box(box):
    if (not isinstance(box, list) or len(box) != 4 or
            not all(type(n) in (int, float) and 0 <= n <= 1 for n in box)):
        raise ValueError('claim_boxes потребує [x, y, ширина, висота] у частках від 0 до 1.')
    x, y, width, height = box
    if width <= 0 or height <= 0 or x + width > 1 or y + height > 1:
        raise ValueError('Порожня рамка або вихід за край зображення у claim_boxes.')


def event_images(prepared, assets):
    """Лише кадри цього S з явною прив’язкою до C. Без підстановки загального URL."""
    from PIL import Image

    result = defaultdict(list)
    for source, (_, _, images, _, _) in prepared.items():
        for path, _, figure, _, _ in images:
            ids = figure.get('claim_ids', [])
            boxes = figure.get('claim_boxes', {})
            if not isinstance(ids, list) or not isinstance(boxes, dict) or set(boxes) - set(ids):
                raise ValueError('claim_boxes має посилатися лише на claim_ids цього кадру.')
            for box in boxes.values():
                check_box(box)
            with Image.open(path) as image:
                expected = 'PNG' if path.suffix.lower() == '.png' else 'JPEG'
                if image.format != expected or getattr(image, 'is_animated', False):
                    raise ValueError('Для профілю потрібний нерухомий кадр відповідного формату PNG/JPEG.')
                image.verify()
            for cid in dict.fromkeys(ids):
                result[source, cid].append((assets[path], figure, boxes.get(cid)))
    return result


def render_profiles(plan, indexes, refs, people, prepared, assets, claim_anchors, source_anchors,
                    link_anchors, levels, status, source_kinds):
    check_privacy(plan, (indexes['P'][key] for kind, key in refs if kind == 'P'))
    images = event_images(prepared, assets)
    profiles = {person: f'person-{n}' for n, person in enumerate(people)}
    quotes = plan.get('source_quotes', {})
    events, links = defaultdict(list), defaultdict(list)
    for n, event in enumerate(plan.get('life_events', [])):
        events[event['person_id'], event['kind']].append((n, event))
    for key in link_anchors:
        for person in indexes['L'][key]['person_ids']:
            links[person].append(key)

    def evidence(event):
        cid = event['claim_id']
        claim = indexes['C'][cid]
        sid = claim['source_id']
        source = indexes['S'][sid]
        ext = claim.get('extensions', {})
        needs_target = event['kind'] in ('birth', 'death') and len(claim['subject_person_ids']) > 1
        if not isinstance(ext, dict) or ((needs_target or 'event_person_id' in ext)
                                        and ext.get('event_person_id') != event['person_id']):
            raise ValueError('Особа події не відповідає extensions.event_person_id твердження ' + cid)
        if claim.get('event_type') and claim['event_type'] != event['kind']:
            raise ValueError('Вид події не відповідає event_type твердження ' + cid)
        if not isinstance(claim['locator'], str) or not claim['locator'].strip():
            raise ValueError('Для події потрібен точний локатор ' + cid)
        confidence = claim['reading_confidence']
        note = 'Висновок' if claim['statement_kind'] == 'inference' else 'У джерелі'
        parts = [
            f'<p>{note} · {escape(claim["normalized_statement"])}</p>',
            f'<p class="small">Впевненість у прочитанні — {levels[confidence["level"]]}. '
            f'{escape(confidence["reason"])}</p>',
            f'<p class="small"><a href="#{claim_anchors[cid]}">Твердження {escape(cid)}</a> · '
            f'<a href="#{source_anchors[sid]}">{escape(sid)} · {escape(source["title"])}</a><br>'
            f'{source_kinds[source["kind"]]} · {escape(claim["locator"])}</p>'
        ]
        if claim.get('derivation'):
            parts.append('<p class="small">Як отримали дату · ' + escape(claim['derivation']) + '</p>')
        frames = images[sid, cid]
        if cid in quotes:
            quote = quotes[cid]
            if frames and not any(quote in figure['transcription'] for _, figure, _ in frames):
                raise ValueError('Звірте source_quotes з транскрипцією кадру для ' + cid)
            parts.append('<blockquote>«' + escape(quote) + '»</blockquote>')
        else:
            parts.append('<p class="small">Окремої дослівної цитати у виданні немає.</p>')
        for src, figure, box in frames:
            label = escape(figure['locator'])
            attr = ' data-box="' + ' '.join(map(str, box)) + '"' if box else ''
            action = 'Збільшити позначене місце' if box else 'Відкрити зображення'
            parts.append(f'<a class="scan" href="{src}"{attr}><img loading="lazy" src="{src}" '
                         f'alt="{escape(sid)} · {label}"><span>{action} · {label}</span></a>')
        if not frames:
            parts.append('<p class="small">У виданні немає кадру для цього твердження.</p>')
        return ''.join(parts)

    cards = []
    for person, anchor in profiles.items():
        name = escape(indexes['P'][person]['display_name'])
        cards.append(f'<details id="{anchor}"><summary>{name} <small>· {escape(person)}</small></summary>')
        for kind, title in KINDS.items():
            records = events[person, kind]
            if kind == 'marriage' and not records:
                continue
            cards.append(f'<h3>{title}</h3>')
            if not records:
                cards.append('<p class="small">Дата у виданні невідома.</p>')
            versions = kind != 'marriage' and len({e['label'] for _, e in records}) > 1
            for i, (n, event) in enumerate(records, 1):
                prefix = f'Версія {i} · ' if versions else ''
                cards.append(f'<article id="event-{n}" data-kind="{title}" tabindex="-1">'
                             f'<a href="#event-{n}">{prefix}{escape(event["label"])}</a>'
                             + evidence(event) + '</article>')
        if links[person]:
            cards.append('<h3>Зв’язки та застереження</h3>')
        for lid in links[person]:
            link = indexes['L'][lid]
            others = ', '.join(escape(indexes['P'][p]['display_name']) for p in link['person_ids'] if p != person)
            cards.append(f'<p><a href="#{link_anchors[lid]}">{escape(lid)} · {others}</a> · '
                         f'{status[link["status"]]}<br><small>Тотожність — '
                         f'{levels[link["identity_confidence"]["level"]]} · спорідненість — '
                         f'{levels[link["relationship_confidence"]["level"]]}</small></p>')
            for conflict in link.get('conflicts', []):
                cards.append('<p class="caution">Суперечність · ' + escape(conflict) + '</p>')
        cards.append('<a href="#scale">↑ До дерева</a></details>')
    path = Path(__file__).resolve().parents[1] / 'templates/family_profiles.html'
    return profiles, Template(path.read_text(encoding='utf-8')).substitute(cards=''.join(cards))
