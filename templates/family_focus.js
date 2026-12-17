(() => {
  const view = document.getElementById('family-focus');
  const stage = view.querySelector('.ff-stage');
  const {root, names, records} = JSON.parse(view.querySelector('script').textContent);
  const path = [{person: root}];

  function navigable(edge) {
    return (edge.status === 'supported' || edge.status === 'accepted_working') &&
      edge.people.length > 1 && (edge.kind !== 'spouses' || edge.people.length === 2);
  }

  // Обходимо лише ті переходи, які можна пройти через картки.
  const adjacent = new Map([[root, []]]);
  for (const edge of records.filter(navigable)) {
    for (const id of edge.people) {
      if (!adjacent.has(id)) adjacent.set(id, []);
      adjacent.get(id).push(edge);
    }
  }
  const groups = [];
  const seen = new Set();
  const visitedEdges = new Set();
  for (const first of adjacent.keys()) {
    if (seen.has(first)) continue;
    const queue = [first];
    seen.add(first);
    for (const person of queue) {
      for (const edge of adjacent.get(person)) {
        if (visitedEdges.has(edge)) continue;
        visitedEdges.add(edge);
        for (const id of edge.people) {
          if (!seen.has(id)) queue.push(id);
          seen.add(id);
        }
      }
    }
    groups.push(first);
  }

  function make(tag, classes, text) {
    const element = document.createElement(tag);
    element.className = classes;
    if (text) element.textContent = text;
    return element;
  }

  function button(label, action) {
    const element = make('button', '', label);
    element.type = 'button';
    element.addEventListener('click', action);
    return element;
  }

  function openGroup(first) {
    path.length = 0;
    visit(first);
  }

  function visit(person, via) {
    const seen = path.findIndex(step => step.person === person);
    if (seen === -1) path.push({person, via});
    else path.splice(seen + 1);
    render();
    const current = stage.querySelector('.ff-current');
    current.focus({preventScroll: true});
    current.scrollIntoView({block: 'center', behavior:
      matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
  }

  function evidence(edge) {
    const link = make('a', '', edge.id + ' · ' + edge.label);
    link.href = '#' + edge.anchor;
    link.title = 'Відкрити рішення й докази';
    return link;
  }

  function trail() {
    const bar = make('div', 'ff-trail');
    if (path[0].person !== root) {
      const note = make('div', 'ff-note', 'Окрема група. У виданні немає прийнятого шляху до початкової особи. ');
      note.append(button('До початкової особи', () => openGroup(root)));
      bar.append(note);
    }
    bar.append(make('strong', '', 'Шлях перегляду'));
    for (const {person, via} of path) {
      if (via) {
        const step = evidence(via);
        if (via.status === 'accepted_working') step.className = 'ff-working';
        bar.append(step);
      }
      bar.append(person === path[path.length - 1].person
        ? make('b', '', names[person]) : button(names[person], () => visit(person)));
    }
    if (path.some(({via}) => via?.context)) {
      bar.append(make('span', 'ff-note', 'Шлях містить контекстний зв’язок. Він не встановлює походження.'));
    }
    return bar;
  }

  function card(person, edge, role) {
    const route = path.some((step, index) => step.via === edge && path[index - 1].person === person);
    const item = make('div', 'ff-card' + (route ? ' ff-route' : '') +
      (edge.status === 'accepted_working' ? ' ff-working' : ''));
    if (role) item.append(make('b', 'ff-label', role));
    const name = button(names[person], () => visit(person, edge));
    name.append(make('span', 'ff-id', person));
    item.append(name, evidence(edge));
    const detail = [edge.nature, 'Впевненість ' + edge.confidence].filter(Boolean);
    if (role && edge.side && edge.context) detail.unshift('Контекстний зв’язок');
    item.append(make('span', '', detail.join(' · ')));
    return item;
  }

  function group(title, items, classes = '') {
    if (!items.length) return;
    const row = make('div', 'ff-group ' + classes);
    const cards = make('div', 'ff-grid');
    cards.append(...items);
    row.append(make('h3', '', title), cards);
    stage.append(row);
  }

  function render() {
    const {person} = path[path.length - 1];
    const mothers = [], fathers = [], parents = [], children = [];
    const siblings = [], spouses = [], context = [], questions = [];
    for (const edge of records) {
      if (!edge.people.includes(person)) continue;
      const others = edge.people.filter(id => id !== person);
      if (!navigable(edge)) {
        const entry = make('div', 'ff-ref');
        const kind = {parent_child: 'Батьківський зв’язок', spouses: 'Шлюб', siblings: 'Брати й сестри'};
        entry.append(evidence(edge), ' · ' + kind[edge.kind] + ' · ' + others.map(id => names[id]).join(' · '));
        questions.push(entry);
      } else if (edge.kind === 'siblings' || edge.kind === 'spouses') {
        const target = edge.kind === 'siblings' ? siblings : spouses;
        for (const id of others) target.push(card(id, edge));
      } else if (edge.context && !(edge.side && edge.child === person)) {
        context.push(card(others[0], edge, edge.child === person ? 'Старший рівень' : 'Молодший рівень'));
      } else if (edge.child !== person) {
        children.push(card(edge.child, edge));
      } else if (edge.side === 'mother') {
        mothers.push(card(edge.parent, edge, 'Мати'));
      } else if (edge.side === 'father') {
        fathers.push(card(edge.parent, edge, 'Батько'));
      } else parents.push(card(edge.parent, edge));
    }

    stage.replaceChildren(trail());
    const named = mothers.length || fathers.length;
    if (named) {
      const pair = make('div', 'ff-parents');
      for (const items of [mothers, fathers]) {
        const branch = make('div', 'ff-branch');
        branch.append(...items);
        pair.append(branch);
      }
      stage.append(pair);
    }
    const neutralTitle = 'Батьківські зв’язки без уточнення ролі';
    if (!named) group(neutralTitle, parents, 'ff-above');
    const current = make('div', 'ff-current');
    current.tabIndex = -1;
    current.append(make('span', 'ff-label', person === root ? 'Початкова особа' : 'Обрана особа'),
      make('strong', '', names[person]), make('span', '', person));
    stage.append(current);
    group('Діти', children, 'ff-below');
    if (named) group(neutralTitle, parents);
    group('Брати й сестри', siblings, 'ff-compact');
    group('Шлюби', spouses, 'ff-compact');
    group('Контекстні зв’язки', context);
    group('Інші записи для перевірки', questions);
    if (stage.childElementCount === 2) {
      stage.append(make('p', '', 'Інших зв’язків для перегляду в цій групі немає.'));
    }
    const otherGroups = groups.filter(first => first !== root && first !== path[0].person);
    group('Окремі групи без прийнятого шляху до початкової особи',
      otherGroups.map(first => button(names[first] + ' · ' + first, () => openGroup(first))), 'ff-groups');
  }

  render();
  view.hidden = false;
})();
