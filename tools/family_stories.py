#!/usr/bin/env python3
"""Локальні підказки для дослідника. Не змінює реєстрів і не встановлює спорідненості."""
import argparse
import json
import re
from collections import defaultdict, deque
from itertools import chain
from pathlib import Path

from research_metrics import ACCEPTED, load


OPEN = {'candidate', 'unresolved'}
UNCHECKED = {'unread', 'machine_ocr_unverified'}
# Шукаємо також у буквальному записі. Навіть точний збіг тут є лише запитом на звірку.
TOPICS = {
    'marriages': ('Повторні шлюби й склад двору',
                  r'вд[оі]в|удов|удів|мачух|отчим|вітчим|пасин|падчер|втор[а-яіѣ]* брак|друг[а-яі]* шлюб|дв[іо]р|household|remarriage'),
    'circle': ('Хрещені й поручителі між гілками',
               r'хрещен(а|і|ий|ого|ою|их|ої|ому|им|ими|у)\b|кум[аоиів]?\b|воспр[иеі][еи]м|поручител|свідок|свідк|свид[еѣ]тел|godparent|witness'),
    'status': ('Стан, заняття і служба',
               r'коза[кцч]|каза[кцч]|селян|крестьян|піддан|поддан|мещан|міщан|шляхт|дворян|священ|іерей|иерей|пономар|дьяк|дяк\b|діакон|диякон|духовен|ремісн|ковал[ьяі]?\b|солдат|рекрут|військов|учител|occupation|military'),
    'property': ('Майно та джерела достатку',
                 r'земл|земел|наділ|надел|ма[йє]н|маєтк|им[еѣ]н|подат|придан|посаг|млин|лавк|крамниц|худоб|инвентар|property|land\b'),
    'court': ('Учасники справи й рішення суду',
              r'суд(?!ин)|поз[ои]в|відповідач|ист[ец]|иск[ауе]?\b|обвин|потерпіл|арешт|вирок|приговор|court|lawsuit'),
    'migration': ('Переселення і місце походження',
                  r'пересел|переї[хз]|прибул|вибул|прибыл|выбыл|емігр|емигр|migration'),
}


def _identities(links, active):
    """Ліс зіставлень із конкретними L для відновлення шляху між згадками."""
    groups = {}
    adjacency = defaultdict(list)

    def group(person):
        while person in groups:
            parent = groups[person]
            groups[person] = groups.get(parent, parent)
            person = groups[person]
        return person

    for link in sorted(links, key=lambda item: item['status'] != 'supported'):
        if link['kind'] != 'identity' or link['status'] not in ACCEPTED:
            continue
        people = link['person_ids']
        if len(people) != 2 or not active.issuperset(people):
            continue
        a, b = people
        left, right = group(a), group(b)
        if left != right:
            groups[right] = left
            adjacency[a].append((b, link['id']))
            adjacency[b].append((a, link['id']))

    def join(a, b):
        queue = deque([(a, [])])
        seen = {a}
        while queue:
            person, edges = queue.popleft()
            if person == b:
                return edges
            for other, edge in adjacency[person]:
                if other not in seen:
                    seen.add(other)
                    queue.append((other, edges + [edge]))
        raise ValueError('Немає шляху тотожності.')

    return {person: group(person) for person in active}, join


def _paths(links, root, groups, join, warnings, limit):
    """Перші сходження. На пару шляхів дозволено щонайбільше одне відкрите L."""
    parents = defaultdict(dict)
    for edge in links:
        if (edge['kind'] != 'parent_child' or edge['status'] not in ACCEPTED | OPEN
                or edge.get('relationship_nature', 'unspecified') not in {'biological', 'adoptive', 'unspecified'}):
            continue
        roles = edge['roles']
        if any(person not in groups for person in roles.values()):
            continue
        child, parent = groups[roles['child']], groups[roles['parent']]
        # Два документи для одного переходу не створюють другого маршруту.
        rank = (edge['status'] in OPEN, edge['status'] != 'supported',
                edge.get('relationship_nature', 'unspecified') == 'unspecified', edge['id'])
        previous = parents[child].get(parent)
        if previous is None or rank < previous[0]:
            parents[child][parent] = rank, edge

    queue = deque([([groups[root]], [root], [], None)])
    seen = defaultdict(list)
    candidates = []
    comparisons = 0
    visits = 1
    while queue:
        path, people, edges, assumption = queue.popleft()
        node = path[-1]
        for other, persons, steps, alternate in seen[node]:
            comparisons += 1
            if comparisons > limit:
                warnings.add('Досягнуто межі порівнянь. Огляд неповний.')
                return candidates
            if assumption and alternate and assumption != alternate:
                continue
            start = 0
            while start < min(len(path), len(other)) and path[start] == other[start]:
                start += 1
            if start == min(len(path), len(other)) or set(path[start:-1]).intersection(other[start:-1]):
                continue  # батьків уже спільної людини повторно не пропонуємо
            shared = join(people[-1], persons[-1])
            candidates.append(dict(topic='convergence', prompt='Де розійшлися й уперше зійшлися дві гілки?',
                                   paths=[people, persons], path_links=[edges, steps], shared_identity=shared,
                                   link_ids=list(dict.fromkeys(edges + steps + shared)), claim_ids=[]))
        seen[node].append((path, people, edges, assumption))
        if len(path) >= 50 and parents[node]:
            warnings.add('Досягнуто межі глибини. Огляд неповний.')
            continue
        for _, edge in parents[node].values():
            is_open = edge['status'] in OPEN
            if assumption and is_open:
                continue
            roles = edge['roles']
            parent = groups[roles['parent']]
            if parent in path:
                warnings.add('Цикл після зіставлення згадок, перевірте ' + edge['id'])
                continue
            if visits >= limit:
                warnings.add('Досягнуто межі маршрутів. Огляд неповний.')
                break
            visits += 1
            via = join(people[-1], roles['child'])
            queue.append((path + [parent], people + [roles['parent']], edges + via + [edge['id']],
                          edge['id'] if is_open else assumption))
    return candidates


def _clues(rows, groups, join):
    # Безособові згадки в каталозі залишаються окремими зачіпками навіть за однакових P та C ID.
    buckets = defaultdict(dict)
    for claim in rows['claims']:
        text = ' '.join(str(claim.get(k, '')) for k in
                        ('event_type', 'text_as_written', 'normalized_statement')).casefold()
        people = [p for p in claim['subject_person_ids'] if p in groups]
        for topic, (_, pattern) in TOPICS.items():
            if re.search(r'\b(?:' + pattern + ')', text):
                for person in people or [None]:
                    key = ('P', groups[person]) if person is not None else ('C', claim['id'])
                    buckets[topic, key][claim['id']] = person
    for (topic, _), claims in buckets.items():
        mentions = list(dict.fromkeys(claims.values()))
        edges = [edge for person in mentions[1:] for edge in join(mentions[0], person)]
        yield dict(topic=topic, prompt=TOPICS[topic][0], claim_ids=list(claims),
                   link_ids=list(dict.fromkeys(edges)), mentions=[p for p in mentions if p])

    # Повторний шлюб чи спільний свідок можливі й без відповідного слова в тексті.
    roles = defaultdict(dict)
    for edge in rows['links']:
        if edge['kind'] not in {'spouses', 'family_circle'} or edge['status'] not in ACCEPTED:
            continue
        pair = edge['person_ids']
        if len(pair) != 2 or not all(p in groups for p in pair):
            continue
        for a, b in (pair, pair[::-1]):
            if groups[a] != groups[b]:
                roles[edge['kind'], groups[a]][groups[b]] = (a, edge['id'])
    for (kind, _), partners in roles.items():
        if len(partners) < 2:
            continue
        topic = 'marriages' if kind == 'spouses' else 'circle'
        first = next(iter(partners.values()))[0]
        edges = [key for person, link in partners.values() for key in join(first, person) + [link]]
        yield dict(topic=topic, prompt=TOPICS[topic][0], claim_ids=[],
                   link_ids=list(dict.fromkeys(edges)), mentions=[first])


def _peers(rows, groups):
    """Майже ровесники з двох поколінь. Ролі й дати навмисно беремо вузько."""
    births = defaultdict(list)
    for claim in rows['claims']:
        date = claim.get('event_date')
        subjects = claim['subject_person_ids']
        if (claim.get('event_type') in {'birth', 'народження'} and len(subjects) == 1
                and claim['statement_kind'] == 'source_statement' and isinstance(date, dict)
                and date.get('precision') == 'exact' and isinstance(date.get('normalized'), str)
                and re.fullmatch(
                    r'[0-9]{4}(-[0-9]{2}-[0-9]{2})?', date['normalized'])):
            births[subjects[0]].append((int(date['normalized'][:4]), claim['id']))
    children = defaultdict(dict)
    for edge in rows['links']:
        if (edge['kind'] == 'parent_child' and edge['status'] in ACCEPTED
                and edge.get('relationship_nature') in {'biological', 'adoptive'}):
            a, b = edge['roles']['parent'], edge['roles']['child']
            if a in groups and b in groups:
                children[a][b] = edge['id']
    if not births:
        return
    for older, siblings in children.items():
        for parent, first in siblings.items():
            for child, second in children.get(parent, {}).items():
                if child not in births:
                    continue
                for relative, third in siblings.items():
                    if len({older, parent, relative, child}) < 4:
                        continue
                    for year, a in births.get(child, []):
                        for other, b in births.get(relative, []):
                            if abs(year - other) <= 5:
                                yield dict(topic='generations', prompt='Як пояснити близький вік у різних поколіннях?',
                                           mentions=[child, relative], claim_ids=[a, b],
                                           link_ids=[first, second, third])


def discover(rows, root, *, limit=10000):
    """Підказки для локального перегляду. Упевненість у висновках оцінює дослідник."""
    active = {p['id'] for p in rows['people'] if not p.get('merged_into')}
    if root not in active:
        raise ValueError('Потрібен ID активної початкової особи.')
    groups, join = _identities(rows['links'], active)
    warnings = set()
    paths = _paths(rows['links'], root, groups, join, warnings, limit)
    links = {link['id']: link for link in rows['links']}
    claims = {claim['id']: claim for claim in rows['claims']}
    sources = {source['id']: source for source in rows['sources']}
    results = []
    seen = set()
    for item in chain(paths, _peers(rows, groups), _clues(rows, groups, join)):
        if len(results) >= limit:
            warnings.add('Досягнуто межі підказок. Огляд неповний.')
            break
        edges = [links[i] for i in item['link_ids']]
        ids = item['claim_ids'] + [i for edge in edges for i in edge['claim_ids']]
        item['claim_ids'] = list(dict.fromkeys(ids))
        key = item['topic'], frozenset(ids), frozenset(item['link_ids'])
        if key in seen:
            continue
        seen.add(key)
        item['evidence'] = []
        for cid in item['claim_ids']:
            claim = claims[cid]
            source = sources[claim['source_id']]
            item['evidence'].append(dict(claim_id=cid, source_id=source['id'], kind=source['kind'],
                                         locator=claim['locator'], reading=claim['reading_confidence']['level'],
                                         derived_from=source.get('derived_from_source_ids', [])))
        item['conditional'] = [e['id'] for e in edges if e['status'] in OPEN]
        item['working'] = [e['id'] for e in edges if e['status'] == 'accepted_working']
        item['non_biological_or_unknown'] = {e['id']: e.get('relationship_nature', 'unspecified')
                                              for e in edges if e['kind'] == 'parent_child'
                                              and e.get('relationship_nature') != 'biological'}
        results.append(item)

    def review_order(item):
        catalog = all(e['kind'] == 'catalog' for e in item['evidence'])
        return (catalog, item['topic'] != 'convergence', bool(item['conditional']),
                not item.get('link_ids'), len(item['claim_ids']) < 2)

    return dict(candidates=sorted(results, key=review_order), warnings=sorted(warnings))


def _dependencies(section, indexes):
    """Явні та опосередковані підстави для застережень і контролю актуальності."""
    todo = [('L', i) for i in section.get('link_ids', [])] + [('C', i) for i in section.get('claim_ids', [])]
    found = set()
    while todo:
        kind, ident = todo.pop()
        if (kind, ident) in found or kind not in {'C', 'L', 'S'}:
            continue
        found.add((kind, ident))
        row = indexes[kind][ident]
        todo.extend((ref['type'], ref['id']) for ref in row.get('depends_on', []))
        if kind == 'L':
            todo.extend(('C', i) for i in row['claim_ids'])
        if kind == 'C':
            todo.append(('S', row['source_id']))
    return sorted(found)


def _automatic_story(scan, indexes):
    # У чернетку власника можна перенести лише те, що вже є на його дереві.
    # Решта потребує зіставлення актів і окремого авторського тексту.
    for item in scan['candidates']:
        if item['topic'] != 'convergence' or item['non_biological_or_unknown']:
            continue
        # Приховані підстави можуть містити невирішені альтернативи.
        if any(indexes[k][i].get('depends_on') or indexes[k][i].get('review_status') in UNCHECKED
               for k, i in _dependencies(item, indexes)):
            continue
        links = [indexes['L'][i] for i in item['link_ids']]
        if any(edge['status'] != 'supported' or edge['kind'] != 'parent_child'
               or not edge['claim_ids'] or edge.get('conflicts')
               or edge['identity_confidence']['level'] != 'high'
               or edge['relationship_confidence']['level'] != 'high' for edge in links):
            continue
        if any(e['reading'] != 'high' or e['kind'] not in {'original_record', 'historical_copy'}
               for e in item['evidence']):
            continue
        paths = item['paths']
        name = indexes['P'][paths[0][-1]]['display_name']
        routes = [' → '.join(indexes['P'][i]['display_name'] for i in path) for path in paths]
        return dict(title='Два шляхи до спільного предка', text=name + ' з’являється у двох гілках дерева.\n'
                    + '\n'.join(routes), link_ids=item['link_ids'])


def select_stories(plan, indexes, scan):
    """Повертає вступ і решту історій. Пошуковий збіг не є текстом для родини."""
    stories = plan.get('stories', [])
    auto = None
    if not isinstance(stories, list) or type(plan.get('auto_stories', True)) is not bool:
        raise ValueError('stories має бути списком, auto_stories має бути логічним значенням.')
    if not stories and plan.get('auto_stories', True) and plan['audience'] == 'owner' and not scan['warnings']:
        auto = _automatic_story(scan, indexes)
        if auto:
            stories = [auto]
    # Серед уже відібраних автором історій вище ставимо ті, що
    # документують обидва шляхи цілком. Окреме слово чи ім’я не дає переваги.
    crossings = [set(item['link_ids']) for item in scan['candidates'] if item['topic'] == 'convergence']
    ranked = []
    for section in stories:
        if not isinstance(section, dict) or not all(isinstance(section.get(k), str) and section[k].strip()
                                                     for k in ('title', 'text')):
            raise ValueError('Для історії потрібні title і text.')
        priority = section.get('priority', 'normal')
        if priority not in ('high', 'normal', 'background'):
            raise ValueError('Невідомий пріоритет історії.')
        dependencies = _dependencies(section, indexes)
        edges = [indexes[k][i] for k, i in dependencies if k == 'L']
        claims = [indexes[k][i] for k, i in dependencies if k == 'C']
        if not section.get('claim_ids') and not any(
                indexes['L'][i]['claim_ids'] for i in section.get('link_ids', [])):
            raise ValueError('Для історії потрібні докази C або L із твердженнями.')
        sources = [indexes[k][i] for k, i in dependencies if k == 'S']
        statuses = {e['status'] for e in edges}
        condition = section.get('condition', '')
        if not isinstance(condition, str):
            raise ValueError('Умова історії має бути текстом.')
        caveat = ''
        if 'rejected' in statuses:
            caveat = 'Серед підстав є відхилена версія.'
        elif all(s['kind'] in {'catalog', 'derivative_index', 'reference_work', 'tree_assertion'} for s in sources):
            caveat = 'Зачіпка для пошуку. Потрібна перевірка за іменним документом.'
        elif any(c['reading_confidence']['level'] in {'low', 'undetermined'} for c in claims):
            caveat = 'Прочитання ще потрібно перевірити.'
        elif any(x.get('review_status') in UNCHECKED for x in claims + sources):
            caveat = 'Потрібна звірка із зображенням.'
        elif statuses & OPEN and not condition.strip():
            caveat = 'Зв’язок із родиною ще не встановлено.'
        notes = [caveat] if caveat else []
        if condition.strip():
            notes.append('Умовна версія. ' + condition.strip())
        if 'accepted_working' in statuses and not condition.strip():
            notes.append('У висновку є робочі зв’язки.')
        story = dict(section, note=' '.join(notes), automatic=section is auto, dependencies=dependencies)
        background = bool(caveat) or priority == 'background'
        named = set(section.get('link_ids', []))
        crossing = any(path <= named for path in crossings)
        rank = background, priority != 'high', bool(condition.strip()), not crossing
        ranked.append((rank, story))
    ranked.sort(key=lambda pair: pair[0])
    featured = min(3, sum(not key[0] for key, _ in ranked))
    ordered = [story for _, story in ranked]
    return ordered[:featured], ordered[featured:]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('root_person_id')
    args = parser.parse_args()
    try:
        result = discover(load(args.root), args.root_person_id)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(1, str(error) + '\n')
