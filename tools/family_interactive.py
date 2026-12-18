"""Дані для віяла й прив’язка позначок до перевірених зображень видання."""


def fan_data(plan, indexes, links, status, levels, natures):
    """Експортуємо тільки показані зв’язки й явно названі в плані альтернативи."""
    root = plan['root_person_id']
    people = {root: indexes['P'][root]['display_name']}
    edges = []
    questions = {q['link_id']: q for q in plan.get('hypotheses', []) if 'alternatives' in q}
    for edge in links:
        child, parent = edge['roles']['child'], edge['roles']['parent']
        for key in (child, parent):
            people[key] = indexes['P'][key]['display_name']
        item = dict(id=edge['id'], child=child, parent=parent, claims=edge['claim_ids'],
                    status=edge['status'], label=status[edge['status']],
                    nature=natures[edge.get('relationship_nature', 'unspecified')],
                    context=edge.get('relationship_nature') not in ('biological', 'adoptive'),
                    identity=levels[edge['identity_confidence']['level']],
                    relationship=levels[edge['relationship_confidence']['level']],
                    alternatives=[])
        question = questions.pop(edge['id'], None)
        if question:
            variants = question['alternatives']
            if edge['status'] != 'accepted_working' or not isinstance(variants, list) or not variants:
                raise ValueError('Для альтернатив потрібен робочий перехід і перелік кандидатів.')
            seen = {child, parent}
            for variant in variants:
                if not isinstance(variant, dict):
                    raise ValueError('Альтернатива потребує person_id та claim_ids.')
                pid, claims = variant.get('person_id'), variant.get('claim_ids')
                if (not isinstance(pid, str) or pid in seen or pid not in indexes['P']
                        or indexes['P'][pid].get('merged_into') or not isinstance(claims, list) or not claims
                        or any(not isinstance(cid, str) or cid not in edge['claim_ids'] for cid in claims)
                        or not any({child, pid} <= set(indexes['C'][cid]['subject_person_ids']) for cid in claims)):
                    raise ValueError('Альтернатива потребує іншої активної особи й доказу щодо неї та дитини.')
                seen.add(pid)
                people[pid] = indexes['P'][pid]['display_name']
                item['alternatives'].append(dict(parent=pid, claims=claims))
        edges.append(item)
    if questions:
        raise ValueError('Альтернативи мають стосуватися переходу на дереві.')
    return dict(root=root, people=people, edges=edges)


def find_detail(path, detail):
    """Лише одне точне входження фрагмента. Рядок із контрастом відсіює порожні поля."""
    from PIL import Image, ImageOps
    with Image.open(path) as page, Image.open(detail) as crop:
        page = ImageOps.exif_transpose(page).convert('RGB')
        crop = ImageOps.exif_transpose(crop).convert('RGB')
        width, height = page.size
        w, h = crop.size
        if w > width or h > height or crop.size == page.size:
            return None
        raw = crop.tobytes()
        offset = max(range(h), key=lambda i: len(set(raw[i*w*3:(i+1)*w*3])))
        pattern = raw[offset*w*3:(offset+1)*w*3]
        if pattern == pattern[:3] * w:
            return None
        match = None
        tries = 0
        for y in range(height - h + 1):
            row = page.crop((0, y + offset, width, y + offset + 1)).tobytes()
            start = row.find(pattern)
            while start != -1:
                if start % 3 == 0:
                    x = start // 3
                    tries += 1
                    if tries > 128:
                        return None
                    if page.crop((x, y, x+w, y+h)).tobytes() == raw:
                        if match:
                            return None
                        match = [x/width, y/height, (x+w)/width, (y+h)/height]
                start = row.find(pattern, start+1)
        return match


def image_regions(figure, path, detail):
    claims = figure.get('claim_ids', [])
    regions = figure.get('regions', [])
    if not isinstance(regions, list):
        raise ValueError('regions має бути списком ділянок кадру.')
    result = []
    for region in regions:
        if not isinstance(region, dict) or region.get('claim_id') not in claims:
            raise ValueError('Ділянка має стосуватися твердження на цьому кадрі.')
        box = region.get('box')
        if (not isinstance(box, list) or len(box) != 4
                or not all(type(n) in (int, float) and 0 <= n <= 1 for n in box)
                or box[0] >= box[2] or box[1] >= box[3]):
            raise ValueError('Потрібен прямокутник box у частках ширини й висоти кадру.')
        result.append((region['claim_id'], box))
    cid = figure.get('detail_claim_id', claims[0] if len(claims) == 1 else None)
    if 'detail_claim_id' in figure and (not detail or cid not in claims):
        raise ValueError('Для detail_claim_id потрібен фрагмент і твердження цього кадру.')
    if detail and cid and not any(key == cid for key, _ in result):
        box = find_detail(path, detail)
        if box:
            result.append((cid, box))
    return result
