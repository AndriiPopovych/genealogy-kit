"""Перегляд найближчих зв’язків із розділу «Твердження й докази»."""
import json
from pathlib import Path


def focus_data(plan, indexes, anchors, statuses, levels, natures):
    options = plan.get('tree_focus', False)
    if options is False:
        return None
    if not isinstance(options, dict) or options.keys() - {'parent_sides'}:
        raise ValueError('tree_focus має містити лише необов’язковий словник parent_sides.')
    sides = options.get('parent_sides', {})
    if not isinstance(sides, dict) or sides.keys() - anchors.keys():
        raise ValueError('У parent_sides потрібні ID зв’язків саме цього видання.')

    root = plan['root_person_id']
    names = {root: indexes['P'][root]['display_name']}
    records = []
    # Не обходимо реєстр. Явно обираємо поля з уже включених рішень.
    for ident, anchor in anchors.items():
        link = indexes['L'][ident]
        kind, status = link['kind'], link['status']
        nature = link.get('relationship_nature', 'unspecified')
        accepted = status in ('supported', 'accepted_working')
        if ident in sides and (
                sides[ident] not in ('mother', 'father') or not accepted or kind != 'parent_child'
                or nature not in ('biological', 'adoptive', 'unspecified')):
            raise ValueError('parent_sides потребує mother або father для прийнятого батьківського зв’язку: ' + ident)
        if kind not in ('parent_child', 'spouses', 'siblings') or status == 'rejected':
            continue
        people = link['person_ids']
        record = dict(id=ident, anchor=anchor, people=people, kind=kind, status=status,
                      label=statuses[status], confidence=levels[link['relationship_confidence']['level']])
        if kind == 'parent_child':
            record.update(child=link['roles']['child'], parent=link['roles']['parent'],
                          side=sides.get(ident, ''), nature=natures[nature],
                          context=nature not in ('biological', 'adoptive'))
        records.append(record)
        for person in people:
            names[person] = indexes['P'][person]['display_name']
    return dict(root=root, names=names, records=records)


def focus_html(data):
    if not data:
        return '', ''
    templates = Path(__file__).resolve().parents[1] / 'templates'
    style = (templates / 'family_focus.css').read_text(encoding='utf-8')
    script = (templates / 'family_focus.js').read_text(encoding='utf-8')
    payload = json.dumps(data, ensure_ascii=False).replace('<', r'\u003c')
    widget = ('<details id="family-focus" hidden><summary>Розглянути гілки за поколіннями</summary>'
              '<div class="ff-stage"></div>'
              f'<script type="application/json">{payload}</script></details>'
              f'<script>{script}</script>')
    return style, widget
