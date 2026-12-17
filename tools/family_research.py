"""Історії пошуку, які редактор явно включив до видання."""
from html import escape

STATES = {'open': 'Питання відкрите', 'partial': 'Часткова відповідь', 'solved': 'Відповідь знайдено'}
KINDS = {'query': 'Що шукали', 'obstacle': 'Перешкода', 'evidence': 'Доказ', 'rejected': 'Відкинута версія'}


def text(obj, key):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError('research_cases потребує тексту в полі ' + key)
    return escape(value.strip())


def references(step, key, allowed):
    ids = step.get(key, [])
    if not isinstance(ids, list) or any(not isinstance(i, str) or i not in allowed for i in ids):
        raise ValueError('research_cases: перевірте склад видання й поле ' + key)
    return list(dict.fromkeys(ids))


def render_research(cases, claims, searches, refs, citation):
    """Увесь текст походить із плану. Із журналу беремо тільки ключі для маніфесту."""
    if not isinstance(cases, list):
        raise ValueError('research_cases має бути списком.')
    if not cases:
        return ''
    parts = ['<section id="research"><h2>Як це з’ясували</h2>']
    for case in cases:
        if not isinstance(case, dict) or case.get('status') not in tuple(STATES):
            raise ValueError('Невідомий стан research_cases.')
        status = case['status']
        steps = case.get('steps')
        if not isinstance(steps, list) or not steps:
            raise ValueError('Додайте кроки пошуку в research_cases.steps.')
        parts.append('<details><summary>' + text(case, 'question') + ' · ' + STATES[status] + '</summary><ol>')
        evidence = False
        for step in steps:
            if not isinstance(step, dict) or step.get('kind') not in tuple(KINDS):
                raise ValueError('Невідомий крок research_cases.')
            kind = step['kind']
            ids = references(step, 'claim_ids', claims)
            search_ids = references(step, 'search_ids', searches)
            if not (ids or search_ids) or (kind in ('evidence', 'rejected') and not ids):
                raise ValueError('Для доказу або відхилення потрібне твердження, для решти кроків — запис пошуку або твердження.')
            refs.update(('SEARCH', ident) for ident in search_ids)
            evidence |= kind == 'evidence'
            parts.append('<li><strong>' + KINDS[kind] + '</strong><p>' + text(step, 'text') + '</p>')
            parts.extend('<p class="small">' + citation(ident) + '</p>' for ident in ids)
            parts.append('</li>')
        parts.append('</ol>')
        if status in ('partial', 'solved') and not evidence:
            raise ValueError('Для відповіді потрібен крок із доказом.')
        if status != 'open' or 'answer' in case:
            parts.append('<p><strong>Що відомо.</strong> ' + text(case, 'answer') + '</p>')
        if status != 'solved' or 'next_check' in case:
            parts.append('<p><strong>Перевірити далі.</strong> ' + text(case, 'next_check') + '</p>')
        parts.append('</details>')
    return ''.join(parts) + '</section>'
