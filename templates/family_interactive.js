(() => {
  function openEvidence() {
    const target = document.getElementById(location.hash.slice(1));
    const notes = target?.closest('details');
    if (notes && !notes.open) {
      notes.open = true;
      target.scrollIntoView();
    }
  }
  window.addEventListener('hashchange', openEvidence);
  window.addEventListener('load', openEvidence);
  const scale = document.querySelector('#scale');
  scale.addEventListener('click', () => {
    const map = document.querySelector('.map');
    const zoom = map.classList.toggle('zoom');
    map.style.setProperty('--map-width', Math.max(map.clientWidth * 1.8, map.querySelector('svg').viewBox.baseVal.width * 1.4) + 'px');
    scale.setAttribute('aria-pressed', String(zoom));
    scale.textContent = zoom ? 'Показати все дерево' : 'Збільшити дерево';
  });
  const choices = document.querySelector('#choices');
  if (choices) {
    const output = choices.querySelector('#handoff');
    const copy = choices.querySelector('#copy');
    const feedback = choices.querySelector('#feedback');
    function update() {
      const answers = [];
      for (const card of choices.querySelectorAll('fieldset')) {
        const choice = card.querySelector('select').value;
        if (!choice) continue;
        const note = card.querySelector('textarea').value.trim();
        answers.push(card.dataset.link + ' · ' + card.querySelector('legend').textContent + '\n' + choice + (note ? '\nМоє пояснення: ' + note : ''));
      }
      output.value = answers.length ? [document.title + ' · ' + document.querySelector('main').dataset.snapshot, ...answers, 'Прошу звірити ці версії з джерелами й пояснити подальший крок.'].join('\n\n') : '';
      copy.disabled = !answers.length;
      feedback.textContent = '';
    }
    choices.addEventListener('input', update);
    choices.addEventListener('change', update);
    copy.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(output.value);
        feedback.textContent = 'Відповіді скопійовано.';
      } catch {
        output.focus(); output.select();
        feedback.textContent = 'Текст виділено. Скопіюйте його через меню браузера або Ctrl+C / ⌘C.';
      }
    });
    update();
  }
})();
// Усі дані походять зі зрізу видання. Вибір гілки живе тільки в цій вкладці.
(() => {
  const {root, people, edges, claims, links} = JSON.parse(document.getElementById('fan-data').textContent);
  function element(tag, text, cls) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function link(target, text, cls) {
    const node = element('a', text, cls);
    node.href = '#' + target;
    return node;
  }

  const records = new Map();
  for (const [id, claim] of Object.entries(claims)) {
    for (const anchor of claim.marks) records.set(anchor, {id, ...claim});
  }
  function highlight(scan, anchor) {
    for (const rect of scan.querySelectorAll('.scan-view .region')) rect.classList.toggle('lit', rect.id === anchor);
    for (const btn of scan.querySelectorAll('[data-mark]')) {
      btn.setAttribute('aria-pressed', String(btn.dataset.mark === anchor));
    }
    const entry = records.get(anchor);
    const caption = scan.querySelector('figcaption');
    const closeup = scan.querySelector('.closeup');
    closeup.hidden = true;
    if (entry) {
      const box = document.getElementById(anchor);
      const w = parseFloat(box.style.width)/100;
      const h = parseFloat(box.style.height)/100;
      if (w < .62 && h < .4) {
        const src = scan.querySelector('.scan-view img');
        const zoom = Math.min(4, .84/w, .55/h);
        const centerX = parseFloat(box.style.left)/100 + w/2;
        const enlarged = src.cloneNode();
        const sheet = element('div', '', 'enlarged-sheet');
        sheet.style.width = (zoom*100) + '%';
        const focus = element('span', '', 'region lit');
        for (const prop of ['left', 'top', 'width', 'height']) focus.style[prop] = box.style[prop];
        sheet.append(enlarged, focus);
        closeup.replaceChildren(sheet);
        closeup.hidden = false;
        closeup.scrollLeft = centerX*sheet.clientWidth - closeup.clientWidth/2;
      }
      caption.replaceChildren(link(entry.anchor, entry.id + ' · ' + entry.source), '  ' + entry.text);
    } else {
      caption.textContent = 'Виберіть запис, щоб побачити його на скані.';
    }
  }
  for (const scan of document.querySelectorAll('.scan')) {
    const buttons = scan.querySelectorAll('[data-mark]');
    for (const btn of buttons) {
      btn.addEventListener('click', () => highlight(scan, btn.dataset.mark));
    }
    highlight(scan, buttons[0].dataset.mark);
  }
  function locate() {
    const id = location.hash.slice(1);
    if (!records.has(id)) return;
    const scan = document.getElementById(id).closest('.scan');
    highlight(scan, id);
    scan.scrollIntoView({block: 'center'});
    scan.querySelector('[aria-pressed="true"]').focus({preventScroll:true});
  }
  window.addEventListener('hashchange', locate);
  window.addEventListener('load', locate);
  document.addEventListener('click', event => {
    const a = event.target.closest('a.proof');
    if (a && a.hash === location.hash) {
      event.preventDefault();
      locate();
    }
  });

  const panel = document.getElementById('fan');
  if (!edges.length) return;
  panel.hidden = document.getElementById('fan-nav').hidden = false;
  panel.setAttribute('aria-label', 'Віялове дерево');
  const heading = element('h3', 'Віялове дерево');
  const note = element('p', 'Виберіть сектор, щоб побачити підстави зв’язку. Кожна наступна дуга показує старше покоління.', 'small');
  const chart = element('div', '', 'fan-chart');
  const info = element('div', '', 'edge-info');
  info.setAttribute('aria-live', 'polite');
  const picker = element('select');
  const field = element('label', 'Зв’язок на схемі');
  field.append(picker);
  const back = element('button', 'До початку дерева', 'plain');
  back.type = 'button';
  panel.append(heading, note, chart, field, info, back);
  const parents = new Map();
  for (const edge of edges) {
    if (!parents.has(edge.child)) parents.set(edge.child, []);
    parents.get(edge.child).push(edge);
  }
  const active = new Map();
  let origin = root;
  let inherited = {weak:false, context:false};
  const ns = 'http://www.w3.org/2000/svg';
  function svg(tag, attrs = {}, text = '') {
    const node = document.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    node.textContent = text;
    return node;
  }
  const pi = Math.PI;
  const point = (r, angle) => [360 - r*Math.cos(angle), 348 - r*Math.sin(angle)];
  function ring(a, b, inner, outer) {
    return 'M' + point(inner,a) + 'L' + point(outer,a) + 'A' + [outer,outer,0,0,1,...point(outer,b)]
        + 'L' + point(inner,b) + 'A' + [inner,inner,0,0,0,...point(inner,a)] + 'Z';
  }
  function shortName(text, n) {
    return text.length > n ? text.slice(0,n-1) + '…' : text;
  }

  function draw(preferred) {
    const sectors = [];
    // Межа стосується видимого фрагмента. Будь-яку гілку можна відкрити окремо.
    function branch(child, a, b, path, weak, context) {
      if (path.length > 3 || sectors.length >= 512) return;
      const list = parents.get(child) || [];
      const step = (b-a) / Math.max(2, list.length);
      list.forEach((edge, index) => {
        const alt = active.get(edge.id);
        const parent = alt ? alt.parent : edge.parent;
        const start = a + index*step;
        const end = start + step;
        const cyclic = path.includes(parent);
        const uncertain = Boolean(weak || alt || edge.status === 'accepted_working');
        const sector = {edge, alt, parent, a:start, b:end, level:path.length,
          weak:uncertain, context:context || edge.context, cyclic};
        sectors.push(sector);
        if (!cyclic) branch(parent, start, end, [...path, parent], uncertain, sector.context);
      });
    }
    branch(origin, 0, pi, [origin], inherited.weak, inherited.context);
    const count = Math.max(2, ...sectors.map(s => s.level));
    const step = (338-94)/count;
    const graph = svg('svg', {viewBox:'0 0 720 388', 'aria-label':'Родовід від ' + people[origin], role:'group'});
    for (let i=0; i<count; i++) {
      graph.append(svg('path', {d:ring(0, pi, 96+i*step, 92+(i+1)*step), fill:'#e9eee7'}));
    }
    // Порожні сектори показують прогалини.
    graph.append(svg('path', {d:'M268 348 A92 92 0 0 1 452 348Z', fill:'#204e40'}));
    const [name, ...surname] = people[origin].split(' ');
    graph.append(svg('text', {x:360,y:304,fill:'white','font-size':22},shortName(name,11)),
                 svg('text', {x:360,y:329,fill:'white','font-size':18},shortName(surname.join(' '),15)));
    picker.replaceChildren();
    sectors.forEach((sector, i) => {
      const {edge, parent, alt, a, b, level} = sector;
      const label = people[edge.child] + ' → ' + people[parent];
      const option = element('option', (i+1) + '. ' + label);
      picker.append(option);
      const group = svg('g', {tabindex:0, role:'button', 'aria-label':option.textContent + ' · ' + (alt ? 'Кандидат' : edge.label)});
      const inner = 96+(level-1)*step;
      const outer = inner + step-4;
      const fill = alt ? '#eed8d0' : sector.weak ? '#f1dfb3' : '#bcdccc';
      group.append(svg('title', {}, option.textContent),
        svg('path', {d:ring(a, b, inner, outer), fill, 'stroke-dasharray':sector.context ? '6 4':'none'}));
      const [x,y] = point((inner+outer)/2,(a+b)/2);
      const space = Math.min(outer-inner, 2*inner*Math.sin((b-a)/2));
      if (space > 28) {
        const words = people[parent].split(' ');
        const max = Math.max(3, Math.floor((space-12)/8.5));
        const lines = max < 5 ? [String(i+1)] : [words[0], words.slice(1).join(' ')].filter(Boolean);
        const longest = Math.max(...lines.map(s => Math.min(max,s.length)));
        const size = Math.max(12, Math.min(21, (space-14)/(.6*longest)));
        lines.forEach((value, j) => {
          group.append(svg('text', {x,y:y + (j-(lines.length-1)/2)*size*1.12 + size*.33,
            'font-size':size,fill:'#203b32'}, shortName(value,max)));
        });
      }
      group.addEventListener('click', () => show(i));
      group.addEventListener('keydown', event => {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); show(i); }
      });
      graph.append(group);
      sector.node = group;
    });
    chart.replaceChildren(graph);
    for (const text of graph.querySelectorAll('g text')) {
      const length = text.getComputedTextLength();
      if (length > step-18) {
        text.setAttribute('textLength', step-18);
        text.setAttribute('lengthAdjust','spacingAndGlyphs');
      }
    }
    const legend = element('div', '', 'legend');
    for (const [cls, label] of [['ok','Обґрунтовано'],['work','Через робочий зв’язок'],['alt','Кандидат'],['empty','Бракує даних']]) {
      legend.append(element('span', label, cls));
    }
    chart.append(legend);
    if (sectors.some(s => s.context)) chart.append(element('p', 'Пунктир позначає контекстну лінію. Її не враховано в кількості предків.', 'small'));
    picker.onchange = () => show(picker.selectedIndex);
    back.hidden = origin === root && !active.size;
    back.onclick = () => { origin = root; inherited = {weak:false, context:false}; active.clear(); draw(); picker.focus(); };

    function show(i) {
      picker.selectedIndex = i;
      for (const [j, s] of sectors.entries()) s.node.setAttribute('aria-pressed', String(i === j));
      const {edge, parent, alt, cyclic, level, weak} = sectors[i];
      info.replaceChildren(element('strong', people[parent]), element('p',
        (alt ? 'Кандидат · лише для порівняння' : edge.label + ' · ' + edge.nature) +
        ' · покоління ' + level, 'small'));
      if (!alt) info.append(element('p', 'Тотожність — ' + edge.identity + '. Спорідненість — ' + edge.relationship + '.', 'small'));
      if (!alt && weak && edge.status === 'supported') info.append(element('p','Ця лінія проходить через непевний перехід.', 'small'));
      if (edge.alternatives.length) {
        const choices = element('div', '', 'alternatives');
        info.append(element('p', 'Порівняйте версії. Зміни видно лише на віялі.', 'small'), choices);
        for (const variant of [null, ...edge.alternatives]) {
          const btn = element('button', people[variant ? variant.parent : edge.parent]);
          btn.type = 'button';
          btn.setAttribute('aria-pressed', String((alt || null) === variant));
          btn.onclick = () => {
            if (variant) active.set(edge.id, variant); else active.delete(edge.id);
            draw(edge.id);
            info.querySelector('[aria-pressed="true"]').focus({preventScroll:true});
          };
          choices.append(btn);
        }
      }
      if (cyclic) info.append(element('p', 'Ця версія повторює особу на шляху. Перевірте зв’язок.'));
      else if (parents.has(parent)) {
        const zoom = element('button', 'Розгорнути цю гілку');
        zoom.type = 'button';
        zoom.onclick = () => { origin = parent; inherited = sectors[i]; draw(); picker.focus(); };
        info.append(zoom);
      }
      info.append(element('h4','Документи та свідчення'));
      for (const cid of (alt || edge).claims) {
        const claim = claims[cid];
        const p = element('p', '', 'small');
        p.append(link(claim.anchor, cid + ' · ' + claim.source), '  ' + claim.text);
        claim.marks.forEach((anchor, j) => p.append(link(anchor, 'Показати на скані' +
          (claim.marks.length > 1 ? ' (' + (j+1) + ')' : ''), 'proof')));
        info.append(p);
      }
      info.append(link(links[edge.id], 'Переглянути рішення ' + edge.id, 'small'));
    }
    show(Math.max(0, sectors.findIndex(s => s.edge.id === preferred)));
  }
  draw();
  if (location.hash === '#fan') window.addEventListener('load', () => {
    if (location.hash === '#fan') panel.scrollIntoView();
  });
})();
