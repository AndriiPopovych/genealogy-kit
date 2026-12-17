#!/usr/bin/env python3
"""Звірка років, імен і посилань у реєстрах. Лише читання."""
import argparse
import json
import re
import unicodedata
from collections import defaultdict
from datetime import date
from itertools import combinations, product

from validate_registry import Validator


def year(value):
    """Рік або однозначна дата. Числа з довільного тексту не витягуємо."""
    if not isinstance(value, str):
        return None
    if re.fullmatch(r'[0-9]{4}', value):
        return int(value) or None
    if re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        try:
            return date.fromisoformat(value).year
        except ValueError:
            return None


def interval(event):
    if not isinstance(event, dict):
        return None
    value, precision = event.get('normalized'), event.get('precision')
    if precision == 'range' and isinstance(value, str):
        match = re.fullmatch(r'([0-9]{4})\s*[-–/]\s*([0-9]{4})', value)
        if match:
            start, end = map(int, match.groups())
            if 0 < start <= end:
                return start, end
    y = year(value)
    if y and precision == 'exact':
        return y, y
    if y and len(value) == 4:
        if precision == 'before' and y > 1:
            return 1, y - 1
        if precision == 'after' and y < 9999:
            return y + 1, 9999


def person_for(claim):
    ids = claim['subject_person_ids']
    ext = claim.get('extensions', {})
    if not isinstance(ext, dict):
        return None
    if 'event_person_id' in ext:
        target = ext['event_person_id']
        return target if target in ids else None
    if len(ids) == 1:
        return ids[0]


def name_key(text):
    if not isinstance(text, str):
        return ''
    text = unicodedata.normalize('NFC', text).casefold()
    text = text.translate(str.maketrans("’‘ʼ\u0060", "''''"))
    words = text.split()
    if len(words) >= 2 and all(any(c.isalpha() for c in w) for w in words):
        return ' '.join(words)
    return ''


def check_cards(index, review):
    # Обидва покажчики на картці необов’язкові.
    for field, kind, members in [('claim_ids', 'C', 'subject_person_ids'),
                                 ('link_ids', 'L', 'person_ids')]:
        expected = defaultdict(set)
        for rid, row in index[kind].items():
            for pid in row[members]:
                expected[pid].add(rid)
        for pid, person in index['P'].items():
            if field not in person:
                continue
            listed = set(person[field])
            for rid in sorted(listed ^ expected[pid]):
                missing = rid not in listed
                review.append({'code': 'missing_reverse' if missing else 'extra_reverse',
                               'person_ids': [pid], field: [rid],
                               'message': f'У {field} бракує посилання.' if missing else
                                          f'У {field} є посилання без згадки особи в записі.'})

    names = defaultdict(set)
    for pid, person in index['P'].items():
        if person.get('merged_into'):
            continue
        names[name_key(person['display_name'])].add(pid)
        variants = person.get('name_variants')
        if isinstance(variants, list):
            for variant in variants:
                if isinstance(variant, dict) and variant.get('kind') == 'as_written':
                    names[name_key(variant.get('text'))].add(pid)
    pairs = {pair for key, ids in names.items() if key for pair in combinations(sorted(ids), 2)}
    for pair in sorted(pairs):
        review.append({'code': 'possible_duplicate', 'person_ids': list(pair),
                       'message': 'Збіг імен. Перевірте, чи це тезки, за документами й оточенням.'})


def report(index):
    conflicts, review, skipped = [], [], []
    events = defaultdict(list)
    check_cards(index, review)
    for cid, claim in index['C'].items():
        kind = claim.get('event_type')
        if kind not in ('birth', 'death', 'marriage'):
            if not kind and claim.get('event_date'):
                skipped.append({'claim_ids': [cid], 'code': 'unknown_event',
                                'message': 'Дата без типу події. Звірте зміст твердження.'})
            continue
        pid = person_for(claim)
        span = interval(claim.get('event_date'))
        if not pid or index['P'][pid].get('merged_into') or not span:
            skipped.append({'claim_ids': [cid], 'code': 'unusable_event',
                            'message': 'Звірте особу події, чинність картки та межі дати.'})
            continue
        events[pid, kind].append((cid, span))
        source = index['S'][claim['source_id']]
        doc = year(source.get('creation_date_as_written'))
        context = claim.get('assertion_context')
        asserted = year(context.get('asserted_event_date')) if isinstance(context, dict) else None
        if (kind == 'birth' and doc and asserted and doc != asserted and
                claim['event_date']['precision'] == 'exact' and span == (doc, doc)):
            review.append({'code': 'document_year_as_birth', 'person_ids': [pid],
                           'claim_ids': [cid], 'source_ids': [source['id']],
                           'message': f'Рік народження збігається з роком документа ({doc}), '
                                      f'а в заяві вказано інший рік події ({asserted}). Звірте акт.'})

    def compare(first, second, code, message, people, link=None):
        a, (a0, a1) = first
        b, (b0, b1) = second
        ca, cb = index['C'][a], index['C'][b]
        cal_a, cal_b = (c['event_date'].get('calendar') or 'unknown' for c in (ca, cb))
        if cal_a != cal_b:
            skipped.append({'code': 'different_calendars', 'claim_ids': [a, b],
                            'message': 'Різні позначки календаря. Перевірте дати вручну.'})
            return
        # Якщо обидва дні вказано точно в тому самому календарі, звіряємо й день.
        da, db = ca['event_date'], cb['event_date']
        if all(d.get('precision') == 'exact' and len(d['normalized']) == 10 for d in (da, db)):
            a0 = a1 = da['normalized']
            b0 = b1 = db['normalized']
        mismatch = a0 > b1
        if code in ('disjoint_birth', 'disjoint_death'):
            mismatch = mismatch or a1 < b0
        if not mismatch:
            return
        row = {'code': code, 'person_ids': people, 'claim_ids': [a, b],
               'source_ids': [ca['source_id'], cb['source_id']],
               'dates': [ca['event_date']['normalized'], cb['event_date']['normalized']],
               'message': message}
        if link:
            row.update(link_ids=[link['id']], status=link['status'])
        # Невизначений характер батьківства не доводить біологічний зв’язок.
        biological = not link or link.get('relationship_nature') == 'biological'
        (conflicts if biological else review).append(row)

    for pid in index['P']:
        births, deaths = events[pid, 'birth'], events[pid, 'death']
        for group, kind, label in [(births, 'birth', 'народження'), (deaths, 'death', 'смерті')]:
            for a, b in combinations(group, 2):
                compare(a, b, 'disjoint_' + kind, f'Інтервали {label} не перетинаються.', [pid])
        for a, b in product(births, deaths):
            compare(a, b, 'death_before_birth', 'Смерть передує народженню.', [pid])

        marriages = events[pid, 'marriage']
        for birth, marriage in product(births, marriages):
            compare(birth, marriage, 'marriage_before_birth', 'Шлюб передує народженню.', [pid])
        for marriage, death in product(marriages, deaths):
            compare(marriage, death, 'marriage_after_death', 'Шлюб записано після смерті.', [pid])

    for link in index['L'].values():
        if (link['kind'] != 'parent_child' or link['status'] not in ('accepted_working', 'supported')
                or link.get('relationship_nature', 'unspecified') not in ('biological', 'unspecified')):
            continue
        parent, child = link['roles']['parent'], link['roles']['child']
        for a, b in product(events[parent, 'birth'], events[child, 'birth']):
            compare(a, b, 'parent_born_later', 'Дата народження батька чи матері пізніша за дату народження дитини.',
                    [parent, child], link)

    return {'writes': False, 'events_checked': sum(map(len, events.values())),
            'conflicts': conflicts, 'review': review, 'skipped': skipped}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', nargs='?', default='.')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    validator = Validator(args.root)
    status = validator.run()
    # Старі реєстри допускають пропущені поля із застереженням.
    if not status and any(issue['code'] == 'required' for issue in validator.issues):
        status = 1
    if status:
        message = 'Спершу перевірте реєстри за допомогою tools/validate_registry.py.'
        print(json.dumps({'error': message, 'writes': False}, ensure_ascii=False) if args.json else message)
        return status
    result = report(validator.index)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    print('Перевірено подій', result['events_checked'])
    for key, title in [('conflicts', 'Суперечності записів'), ('review', 'До звірки'),
                       ('skipped', 'Пропущено')]:
        print(title, len(result[key]))
        for row in result[key]:
            refs = [f'{k}={",".join(v)}' for k, v in row.items() if k.endswith('_ids') or k == 'dates']
            print('  ', row['message'], *refs)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
