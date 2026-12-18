(() => {
  'use strict';
  const data = JSON.parse(document.querySelector('#records').textContent);
  const index = rows => new Map(rows.map(item => [item.id, item]));
  const people = index(data.people), sources = index(data.sources), claims = index(data.claims);
  const main = document.querySelector('main');
  const unique = values => [...new Set(values)];
  const esc = value => String(value ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&#39;');
  const url = (view, id) => '#' + view + '/' + encodeURIComponent(id);
  const name = id => people.get(id).display_name;
  const person = id => `<a href="${esc(url('person', id))}">${esc(name(id))}</a>`;
  const type = {original_record:'Оригінал', family_testimony:'Родинне свідчення',
    derivative_index:'Покажчик', tree_assertion:'Родинна схема', research_report:'Дослідження'};
  const status = {accepted_working:'Робоча версія', supported:'Обґрунтовано',
    candidate:'Кандидат', unresolved:'Не з’ясовано', rejected:'Відхилено'};
  const nature = {adoptive:'усиновлення', step:'вітчим або мачуха', household:'одне господарство',
    biological:'біологічний', unspecified:'тип не уточнено', other:'інший'};
  const levels = {high:'висока', medium:'середня', low:'низька', undetermined:'не визначена'};
  const labels = {doc:'▤ Документ', story:'◌ Зі слів', work:'≈ Версія', maybe:'? Кандидат', plain:'○ Картка'};
  const known = new Map(), mentions = new Map(), links = new Map();
  for (const id of people.keys()) {
    known.set(id, []); mentions.set(id, []); links.set(id, []);
  }
  for (const fact of data.claims) {
    for (const id of fact.subject_person_ids) mentions.get(id).push(fact);
  }
  const kin = edge => ['supported','accepted_working'].includes(edge.status) &&
    (['parent_child','siblings'].includes(edge.kind) ||
     (edge.kind === 'spouses' && edge.person_ids.length === 2));
  const possible = edge => ['candidate','unresolved'].includes(edge.status) && edge.kind !== 'family_circle';
  function others(edge, id) {
    if (edge.kind !== 'parent_child') return edge.person_ids.filter(p => p !== id);
    const {parent, child} = edge.roles;
    return id === child ? [parent] : id === parent ? [child] : [];
  }
  function role(edge, id) {
    if (edge.kind === 'parent_child') return edge.roles.child === id ? 'Хтось із батьків' : 'Дитина';
    return ({siblings:'Брат або сестра', spouses:'Подружжя', identity:'Збіг записів',
      family_circle:'Родинне коло'})[edge.kind] || 'Згадка';
  }
  for (const edge of data.links) {
    for (const id of edge.person_ids) {
      links.get(id).push(edge);
      if (!kin(edge)) continue;
      for (const next of others(edge, id)) {
        const step = edge.kind !== 'parent_child' ? 0 : edge.roles.child === id ? -1 : 1;
        known.get(id).push({next, edge, step});
      }
    }
  }
  // Кожну людину показуємо лише раз. Показаний шлях не є оцінкою ймовірності.
  function walk(root, up = false) {
    const found = new Map([[root, {row:0}]]), queue = [root];
    for (const id of queue) {
      for (const {next, edge, step} of known.get(id)) {
        if (found.has(next) || (up && step !== -1)) continue;
        found.set(next, {prev:id, edge, row:found.get(id).row + step});
        queue.push(next);
      }
    }
    return found;
  }
  const order = new Map(data.people.map((p, i) => [p.id, i]));
  for (const edges of known.values()) edges.sort((a, b) => order.get(a.next) - order.get(b.next));
  const family = walk(data.root);
  const parents = id => unique(known.get(id).filter(e => e.step === -1).map(e => e.next));
  const searching = id => parents(id).length < 2 || links.get(id).some(possible);
  function grade(id, edge) {
    if (edge?.status === 'accepted_working') return 'work';
    const kinds = mentions.get(id).filter(c => c.statement_kind === 'source_statement')
      .map(c => sources.get(c.source_id).kind);
    if (kinds.includes('original_record')) return 'doc';
    if (kinds.includes('family_testimony')) return 'story';
    return 'plain';
  }
  function year(id) {
    const y = unique(mentions.get(id).map(f => f.year).filter(Boolean));
    return y.length === 1 ? y[0] : y.length ? 'Роки різняться' : '';
  }
  function badge(key) { return `<span class="badge ${key}">${labels[key]}</span>`; }
  function initials(id) {
    return esc(name(id).trim().split(/\s+/).slice(0, 2).map(x => Array.from(x)[0]).join(''));
  }
  function card(id, key, selected, desc) {
    return `<a class="card ${key}${selected ? ' selected' : ''}" href="${esc(url('person', id))}" title="${esc(name(id))}">
      <span class="monogram">${initials(id)}</span>
      <b>${esc(name(id))}</b><small>${esc(desc || year(id))}</small>${badge(key)}</a>`;
  }

  // Ряди вирівняні відносно вибраної людини. Гіпотезам виділено власні місця
  // збоку від групи, їх не обходимо і не додаємо до лічильника родини.
  function layout(root, up, show) {
    const found = walk(root, up), rows = new Map(), points = new Map(), guesses = [];
    for (const [id, info] of found) {
      if (!rows.has(info.row)) rows.set(info.row, []);
      rows.get(info.row).push(id);
    }
    const same = rows.get(0);
    if (same.length > 2) {
      const partner = known.get(root).find(e => e.edge.kind === 'spouses' && same.includes(e.next));
      if (partner) same.splice(1, same.length - 1, partner.next, ...same.slice(1).filter(x => x !== partner.next));
      const half = Math.floor((same.length - 1) / 2);
      if (half) same.unshift(...same.splice(-half));
    }
    for (const [row, ids] of rows) {
      const pitch = row === -1 && ids.length === 2 && rows.get(-2)?.length >= 4 ? 400 : 210;
      ids.forEach((id, i) => points.set(id, {x:(i - (ids.length - 1) / 2) * pitch, y:row * 195}));
    }
    if (show) for (const [row, ids] of rows) {
      const bounds = [points.get(ids[0]).x, points.get(ids.at(-1)).x];
      for (const id of ids) for (const edge of links.get(id).filter(possible)) {
        for (const next of others(edge, id)) {
          if (found.has(next) || !['parent_child','siblings','spouses','identity'].includes(edge.kind)) continue;
          const side = points.get(id).x > 0 ? 1 : 0;
          bounds[side] += side ? 210 : -210;
          guesses.push({id, edge, next, x:bounds[side], y:row * 195});
        }
      }
    }
    return {found, points, guesses};
  }
  function draw(root, up, show) {
    const {found, points, guesses} = layout(root, up, show);
    const all = [...points.values(), ...guesses], xs = all.map(p => p.x), ys = all.map(p => p.y);
    const x0 = 124 - Math.min(...xs), y0 = 120 - Math.min(...ys);
    const width = x0 + Math.max(...xs) + 124, height = y0 + Math.max(...ys) + 95;
    let paths = '', cards = '';
    function connect(a, b, style, title, child, parent) {
      let path;
      if (a.y !== b.y) {
        // Розводимо входи до дитини. Спільна поперечина при різних
        // батьках могла б намалювати ще один, хибний, зв’язок.
        const list = parents(child);
        // Для бічного зв’язку з іншим рядом зберігаємо центральний вхід.
        const dx = list.includes(parent) ? 50 * ((list.indexOf(parent) + .5) / list.length - .5) : 0;
        const x = b.x + dx, mid = (a.y + b.y) / 2, step = Math.sign(b.y - a.y);
        path = `M${a.x} ${a.y + 64 * step} C${a.x} ${mid},${x} ${mid},${x} ${b.y - 64 * step}`;
      } else {
        const between = all.some(p => p.y === a.y && (p.x-a.x)*(p.x-b.x) < 0);
        path = between ? `M${a.x} ${a.y}v77H${b.x}V${b.y}` : `M${a.x} ${a.y}H${b.x}`;
      }
      paths += `<path d="${path}" class="${style}"><title>${esc(title)}</title></path>`;
    }
    function place(p, content) {
      cards += `<div class="place" style="left:${x0+p.x}px;top:${y0+p.y}px">${content}</div>`;
    }
    for (const [id, p] of points) {
      const edge = found.get(id).edge;
      const note = searching(id) ? `<a class="seek" href="${esc(url('check', id))}">Ще шукаємо ↗</a>` : '';
      place(p, note + card(id, grade(id, edge), id === root));
      for (const e of known.get(id)) {
        if (!points.has(e.next) || (e.step ? e.step < 0 : up || id >= e.next)) continue;
        const tip = [name(id),role(e.edge, id),name(e.next),status[e.edge.status],nature[e.edge.relationship_nature]].filter(Boolean);
        connect(p, points.get(e.next), e.edge.status === 'accepted_working' ? 'weak' : '', tip.join(' · '), e.next, id);
      }
    }
    for (const guess of guesses) {
      const {id, edge, next} = guess;
      connect(points.get(id), guess, 'guess', role(edge, id) + ' · ' + name(id));
      place(guess, card(next, 'maybe', false, role(edge, id)) +
        `<a class="seek" href="${esc(url('check', id))}">Підстава ↗</a>`);
    }
    const options = [...found.keys()].map(id =>
      `<option value="${esc(id)}">${esc(name(id))}</option>`).join('');
    main.innerHTML = `<div class="tree">
      <div class="toolbar"><div class="switch"><button data-mode="all" aria-pressed="${!up}">Вся родина</button>
      <button data-mode="up" aria-pressed="${up}">До батьків</button></div>
      <select aria-label="Центр дерева">${options}</select>
      <button id="hyp" aria-pressed="${show}">Кандидати ${show ? '✓' : '+'}</button></div>
      <div class="field" tabindex="0" aria-label="Дерево з прокручуванням">
        <div class="paper"><div class="world" style="width:${width}px;height:${height}px">
        <svg width="${width}" height="${height}" aria-hidden="true"><g transform="translate(${x0} ${y0})">${paths}</g></svg>
        ${cards}</div></div>
      </div>
      <div class="tools"><button title="Збільшити" aria-label="Збільшити">+</button>
        <button title="Зменшити" aria-label="Зменшити">−</button><button title="Вмістити" aria-label="Вмістити">⛶</button></div>
      <footer><span>На схемі <b>${found.size}</b> · гіпотез ${guesses.length}</span>
      <a href="#outside">Поза основною гілкою · ${people.size-family.size} ↗</a>
      <button id="legend">Як читати схему</button></footer></div>`;
    const $ = s => main.querySelector(s);
    $('#hyp').onclick = () => draw(root, up, !show);
    $('select').onchange = e => { location.hash = url('tree', e.target.value); };
    for (const button of main.querySelectorAll('[data-mode]')) {
      button.onclick = () => draw(root, button.dataset.mode === 'up', show);
    }
    $('#legend').onclick = legend;
    for (const link of main.querySelectorAll('.seek')) {
      link.onclick = event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        const id = decodeURIComponent(link.hash.slice('#check/'.length));
        const box = document.createElement('dialog');
        box.setAttribute('aria-label', 'Ще шукаємо · ' + name(id));
        box.innerHTML = `<div class="row"><a href="${esc(url('person', id))}">${esc(name(id))} ↗</a>
          <form method="dialog"><button>Закрити</button></form></div>
          ${trail(id)}${pendingChecks(id)}`;
        main.append(box);
        box.onclose = () => box.remove();
        box.showModal();
      };
    }
    const field = $('.field'), paper = $('.paper'), world = $('.world');
    let scale;
    function zoom(value, fit = false) {
      const w = field.clientWidth, h = field.clientHeight;
      const size = Math.min(w / width, h / height);
      scale = Math.max(Math.min(size, .35), Math.min(2, value ?? (fit ? size : Math.max(w < 600 ? .75 : .82, Math.min(1.18, size)))));
      const left = Math.max(0, (w - width * scale) / 2), top = Math.max(0, (h - height * scale) / 2);
      paper.style.width = Math.ceil(width * scale + 2 * left) + 'px';
      paper.style.height = Math.ceil(height * scale + 2 * top) + 'px';
      world.style.transform = `translate(${left}px,${top}px) scale(${scale})`;
      const center = points.get(root);
      field.scrollTo((x0 + center.x) * scale + left - w / 2, y0 * scale + top - h / 2);
    }
    const [plus, minus, fit] = main.querySelectorAll('.tools button');
    plus.onclick = () => zoom(scale * 1.2);
    minus.onclick = () => zoom(scale / 1.2);
    fit.onclick = () => zoom(null, true);
    window.onresize = () => zoom();
    zoom();
  }

  function legend() {
    const box = document.createElement('dialog');
    box.innerHTML = `<h2>Як читати схему</h2>
      <p>${badge('doc')} Є згадка в оригіналі. Вона сама по собі не доводить спорідненість.</p>
      <p>${badge('story')} Є родинне свідчення без прямої згадки в оригіналі.</p>
      <p>${badge('work')} Пунктир позначає прийняту робочу версію. Вона має перевагу над позначкою джерела.</p>
      <p>${badge('maybe')} Крапки ведуть до непевного зв’язку або можливого збігу записів.
      Гіпотези не розширюють родину. Відхилені версії є лише в картках.</p>
      <p>${badge('plain')} Інші записи або брак відомостей про джерело.</p>
      <p>Ряди приблизні. У режимі «До батьків» враховано всі записані типи батьківства.
      Точні ролі й підстави кожного зв’язку шукайте в картці.</p><form method="dialog"><button>Закрити</button></form>`;
    main.append(box);
    box.onclose = () => box.remove();
    box.showModal();
  }

  function confidence(label, score, basis) {
    if (!score) return '';
    return `<p class="muted">${label} · ${esc(levels[score.level] || score.level)}. ${esc(score.reason === basis ? '' : score.reason)}</p>`;
  }
  function trail(id) {
    if (!family.has(id)) return '<p>Шляху до початкової особи ще не встановлено.</p>';
    const parts = [person(id)];
    while (id !== data.root) {
      const {edge, prev} = family.get(id);
      const working = edge.status !== 'supported';
      parts.unshift(person(prev), working ? '<span class="work">┄ версія ┄</span>' : ' → ');
      id = prev;
    }
    return `<div class="trail">${parts.join(' ')}</div>`;
  }
  function statement(c, full = false) {
    const s = sources.get(c.source_id);
    const title = c.statement_kind === 'inference' ? 'Висновок' : type[s.kind] || s.kind;
    return `<article class="fact"><div class="meta">${esc(c.id)} · ${esc(title)}</div>
      <p>${esc(c.normalized_statement)}</p>
      ${full ? c.subject_person_ids.map(person).join(' · ') :
      `<a href="${esc(url('source', s.id) + '/' + encodeURIComponent(c.id))}">${esc(s.title)} ↗</a>`}
      <div class="muted">${esc(s.id)} · ${esc(c.locator)}</div>
      <details><summary>Прочитання</summary>${c.statement_kind === 'inference' ? '' : `<blockquote>${esc(c.text_as_written)}</blockquote>`}
      ${confidence('Впевненість', c.reading_confidence)}</details></article>`;
  }
  function relation(id, edge) {
    const other = others(edge, id);
    const text = edge.kind === 'parent_child' ? ' · ' + (nature[edge.relationship_nature] || 'тип не уточнено') : '';
    const check = edge.next_discriminating_check || edge.revisit_if;
    const color = possible(edge) ? 'maybe' : edge.status === 'accepted_working' ? 'work' : '';
    return `<article class="rel"><div class="meta ${color}">${esc(status[edge.status] || edge.status)} · ${esc(edge.id)}</div>
      <strong>${esc(role(edge, id))}${esc(text)}</strong>
      <div>${other.map(person).join(' · ')}</div>
      ${edge.conflicts.map(c => `<p class="work">Розбіжність · ${esc(c)}</p>`).join('')}
      <details ${possible(edge) ? 'open' : ''}><summary>Підстави та перевірка</summary>
        <p>${esc(edge.basis)}</p>${confidence('Тотожність', edge.identity_confidence, edge.basis)}
        ${confidence('Спорідненість', edge.relationship_confidence, edge.basis)}
        ${edge.alternatives.map(c => `<p>Інша версія · ${esc(c)}</p>`).join('')}
        ${edge.alternative_search_scope ? `<p>Межі перевірки · ${esc(edge.alternative_search_scope)}</p>` : ''}
        ${check ? `<p>Наступна перевірка · ${esc(check)}</p>` : ''}
        ${edge.claim_ids.map(cid => claims.get(cid)).filter(Boolean).map(c =>
          `<a href="${esc(url('source', c.source_id) + '/' + encodeURIComponent(c.id))}">${esc(c.id)} · ${esc(c.locator)}</a>`).join('<br>')}
      </details></article>`;
  }
  const toTree = id => `<a class="pill" href="${esc(url('tree', id))}">← На схему</a>`;
  function pendingChecks(id) {
    const possibleLinks = links.get(id).filter(possible);
    return !searching(id) ? '' : `<section class="checks" id="checks">
      <h2>Ще шукаємо</h2>${parents(id).length < 2 ? '<p>Перевіряємо, кого ще можна вказати серед батьків.</p>' : ''}
      ${possibleLinks.map(l => relation(id, l)).join('')}</section>`;
  }
  function profile(id, check) {
    const all = links.get(id);
    const facts = mentions.get(id), docs = unique(facts.map(c => c.source_id)).map(s => sources.get(s));
    const media = docs.filter(s => s.images.length).map(s =>
      `<a href="${esc(url('source', s.id))}"><img src="${s.images[0]}" alt="">${esc(s.title)} ↗</a>`).join('');
    const other = all.filter(e => !kin(e) && !possible(e));
    main.innerHTML = `<div class="page">
      <div class="row">${toTree(id)}<a href="#tree">Початкова особа ↗</a></div>
      <div class="columns"><div><span class="meta">${esc(id)} · Картка людини</span>
      <h1>${esc(name(id))}</h1>${trail(id)}
      ${media ? `<div class="media">${media}</div>` : ''}
      <h2>Згадки у джерелах · ${facts.length}</h2>
      ${facts.map(c => statement(c)).join('') || '<p>Окремих згадок ще немає.</p>'}</div>
      <aside>${pendingChecks(id)}<section><h2>Родина</h2>
      ${all.filter(kin).map(l => relation(id, l)).join('') || '<p>Родинні зв’язки поки не встановлено.</p>'}</section>
      ${other.length ? `<section><h2>Інші зіставлення</h2>${other.map(l => relation(id, l)).join('')}</section>` : ''}
      </aside></div></div>`;
    if (check) document.getElementById('checks')?.scrollIntoView({block:'center'});
  }
  function source(id, selected) {
    const matching = data.claims.filter(c => c.source_id === id);
    matching.sort((a, b) => Number(b.id === selected) - Number(a.id === selected));
    const s = sources.get(id);
    main.innerHTML = `<div class="page"><a href="#sources" class="pill">← Усі джерела</a>
      <h1>${esc(s.title)}</h1><p>${esc(id)} · ${esc(type[s.kind] || s.kind)} · ${esc(s.locator)}</p>
      <div class="columns"><div>${s.images.map((img, i) =>
        `<button class="sheet" aria-label="Збільшити кадр ${i+1}" aria-pressed="false"><img src="${img}" alt="Кадр ${i+1}"></button>`
      ).join('') || '<p>До цього перегляду зображень не додано.</p>'}</div>
      <aside>${matching.map(c => statement(c, true)).join('')}</aside></div></div>`;
    for (const el of main.querySelectorAll('.sheet')) {
      el.onclick = () => el.setAttribute('aria-pressed', el.getAttribute('aria-pressed') !== 'true');
    }
  }
  function list(view) {
    const docs = view === 'sources', outside = view === 'outside';
    const items = docs ? data.sources : data.people.filter(p => !outside || !family.has(p.id));
    main.innerHTML = `<div class="page">
      <h1>${docs ? 'Джерела' : outside ? 'Поза основною гілкою' : 'Люди'} · ${items.length}</h1>
      ${docs ? '' : '<p><a href="#people">Усі записи</a> · <a href="#outside">Без шляху до початкової особи</a></p>'}
      <input type="search" aria-label="Пошук" placeholder="Пошук за назвою, ім’ям або номером">
      <div class="list"></div></div>`;
    const input = main.querySelector('input');
    input.oninput = () => {
      const q = input.value.trim().toLocaleLowerCase('uk');
      main.querySelector('.list').innerHTML = items.filter(r =>
        [r.id, r.title || r.display_name].join(' ').toLocaleLowerCase('uk').includes(q)).map(({id}) =>
          `<div class="row">${docs ? `<a href="${esc(url('source', id))}">${esc(sources.get(id).title)}</a>` : person(id)}
          <small>${esc(id)}</small>${docs ? '' : toTree(id)}</div>`).join('') || '<p>Немає збігів</p>';
    };
    input.oninput();
  }
  function render() {
    window.onresize = null;
    let [view, arg, record] = location.hash.slice(1).split('/');
    let id;
    try { id = decodeURIComponent(arg ?? ''); record = decodeURIComponent(record ?? ''); } catch { view = 'tree'; }
    main.focus({preventScroll:true});
    window.scrollTo(0, 0);
    const tab = ['people','outside','person','check'].includes(view) ? 'people' :
      ['source','sources'].includes(view) ? 'sources' : 'tree';
    for (const a of document.querySelectorAll('nav a')) a.classList.toggle('current', a.hash === '#' + tab);
    if (['people','outside','sources'].includes(view)) list(view);
    else if (view === 'source' && sources.has(id)) source(id, record);
    else if (['person','check'].includes(view) && people.has(id)) profile(id, view === 'check');
    else draw(people.has(id) ? id : data.root, false, true);
  }
  document.querySelector('#scope').textContent = data.demo ? 'Вигаданий приклад' : 'Приватна копія';
  window.addEventListener('hashchange', render);
  render();
})();
