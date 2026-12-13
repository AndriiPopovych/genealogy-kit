# Лендінг genealogy-kit

Файли сайту редагуються в `site/`. Для перегляду з кореня комплекту запустіть:

```sh
python3 -m http.server 4173 --bind 127.0.0.1 --directory site
```

GitHub Pages публікує корінь гілки `gh-pages` репозиторію `AndriiPopovych/genealogy-kit`. Для публікації перенесіть з перевіреного зрізу `index.html`, `styles.css`, `app.js`, `icon.svg`, `feedback/index.html`, порожній `.nojekyll` і кореневий `.gitattributes` для PDF. Збережіть `CNAME`, якщо його встановлено в налаштуваннях Pages.

До тієї самої публікації покладіть дозволений пакет як `genealogy-kit.zip` і демонстрацію як `report.pdf`. Зберіть ZIP за [переліком комплекту](../guide/release.md), а PDF візьміть із [вигаданого прикладу](../examples/synthetic/exports/family-report/report.pdf). Новий ZIP і копію PDF у `site/` не зберігайте. Без цих двох артефактів локальний HTTP-сервер показує сторінку, а локальні посилання завантаження працюють після їх додавання до тимчасової копії сайту.

## Статистика відвідувань

Cloudflare Web Analytics збирає статистику заходів і переглядів головної сторінки. Після публікації відкрийте `https://rodovid.popovych.dev/` і перевірте, чи з’явився перегляд у розділі **Observability → Analytics → Web Analytics** кабінету Cloudflare. [Показники Cloudflare](https://developers.cloudflare.com/web-analytics/data-metrics/).

## Заміна форми відгуку

Агент дає посилання на сталу адресу [rodovid.popovych.dev/feedback/](https://rodovid.popovych.dev/feedback/). Вона відкриває форму автоматично. Якщо перехід не спрацює, сторінка показує посилання на ту саму форму.

Для заміни форми оновіть обидві адреси в [feedback/index.html](feedback/index.html), у `meta refresh` і посиланні, та опублікуйте файл за тим самим шляхом. Використовуйте публічне посилання респондента. Перед публікацією перевірте форму без входу й переконайтеся, що в неї не можна завантажити родинні файли. Після публікації відкрийте сталу адресу й перевірте, що вона веде до нової форми. [Схема вимірювання](../guide/feedback.md).
