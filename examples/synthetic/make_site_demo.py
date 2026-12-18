#!/usr/bin/env python3
"""Створити в новій папці вигаданий реєстр для перегляду родинного сайту."""
import argparse
import hashlib
import json
from pathlib import Path

DEMO = "Навчальний приклад. Усі імена, події та документи вигадані."
DATE = "2025-04-02"  # Дата у вигаданому журналі.
# Ім’я, дата народження, мати, батько. Порядок задає P1…P14.
ROWS = [
    ("Лада Зорецвіт", "1978-06-23", 2, 3),
    ("Рута Медолист", "1953-09-18", 4, 5),
    ("Орест Зорецвіт", "1951-02-26", 6, 7),
    ("Мальва Траволист", "1926-03-14", None, None),
    ("Данило Медолист", "1925-05-12", None, None),
    ("Зоряна Росогай", "1928-07-28", None, None),
    ("Яромир Зорецвіт", "1924-11-21", None, None),
    ("Квіта Зорецвіт", "1980-08-13", 2, 3),
    ("Любомир Вербосад", None, None, None),
    ("Соломія Вербосад", "2001-04-09", 1, 9),
    ("Дем’ян Вербосад", "2006-12-07", 1, 9),
    ("Устина Траволист", "1903-06-16", None, None),
    ("Тиміш Лугосвіт", "1902-10-08", None, None),
    ("Мальва Т.", None, None, None),
]


def draw_page(table, font):
    from PIL import Image, ImageDraw, ImageFont

    page = Image.new("RGB", (1500, 1140), "#faf3df")
    pen = ImageDraw.Draw(page)

    def write(x, y, text, size, color="#293c39"):
        pen.text((x, y), text, font=ImageFont.truetype(str(font), size), fill=color)

    pen.rectangle((42, 42, 1458, 1098), outline="#a38d68", width=2)
    write(85, 77, "Книга народжень", 60)
    write(1170, 98, "Аркуш 1", 35)
    pen.rectangle((75, 185, 1425, 245), fill="#31534c")
    for i, row in enumerate([("№", "Ім’я", "Дата", "Мати", "Батько")] + table):
        y = 185 + i * 60
        for x, cell in zip((93, 175, 547, 825, 1120), row):
            write(x, y + 12, cell, 28, "#fff9e9" if not i else "#293c39")
        pen.line((75, y + 60, 1425, y + 60), fill="#bbab8d", width=2)
    write(90, 1040, DEMO, 26, "#96462e")
    return page


def build(root, font=None):
    if root.exists():
        raise FileExistsError(root)
    people, claims, links, sources, table = [], [], [], [], []
    docs = {"S1": "Книга народжень", "S2": "Розповідь Квіти", "S3": "Альбом майстерні"}

    def fact(source, ids, text, **fields):
        number = 1 + sum(c["source_id"] == source for c in claims)
        cid = f"C{len(claims) + 1}"
        claims.append(dict(id=cid, source_id=source, subject_person_ids=[f"P{i}" for i in ids],
                           text_as_written=text, normalized_statement=text, statement_kind="source_statement",
                           locator=f"Аркуш 1, рядок {number}", reading_confidence={
                               "level": "high", "reason": "Текст у навчальному записі чіткий."}, **fields))
        return cid

    def link(kind, a, b, evidence, basis, status="supported", check="Звірити з іншим примірником запису."):
        ids = [f"P{a}", f"P{b}"]
        roles = {"parent": ids[0], "child": ids[1]} if kind == "parent_child" else {}
        level = {"supported": "high", "accepted_working": "medium", "candidate": "low"}[status]
        confidence = dict(level=level, reason=basis)
        relationship = (dict(level="undetermined", reason="Перевіряємо лише тотожність.")
                        if kind == "identity" else confidence)
        links.append(dict(id=f"L{len(links) + 1}", kind=kind, person_ids=ids, roles=roles, claim_ids=evidence,
                          status=status, relationship_nature="unspecified", basis=basis, conflicts=[],
                          identity_confidence=confidence, relationship_confidence=relationship,
                          alternative_search_scope="Порівняно всі імена та дати в трьох навчальних записах.",
                          assessed_by="Автор прикладу", assessed_at=DATE, next_discriminating_check=check,
                          revisit_if="З’явиться запис з іншими іменами або датами."))

    births = {}
    for i, (name, date, mother, father) in enumerate(ROWS, 1):
        people.append(dict(id=f"P{i}", display_name=name, living_status="unknown"))
        if not date:
            continue
        mom = "М. Траволист" if i == 2 else ROWS[mother - 1][0] if mother else "—"
        dad = ROWS[father - 1][0] if father else "—"
        written = ".".join(reversed(date.split("-")))
        table.append((str(len(table) + 1), name, written, mom, dad))
        text = f"{name}, {written}." + (f" Мати — {mom}, батько — {dad}." if mother else "")
        births[i] = fact("S1", [i], text, event_type="birth", event_date=dict(
            as_written=written, normalized=date, precision="exact", calendar="gregorian"))
        for parent in (mother, father):
            if parent and (parent, i) != (4, 2):
                link("parent_child", parent, i, [births[i]], "У записі про народження збігаються ім’я та прізвище.")

    for a, b in [(2, 3), (4, 5), (6, 7), (1, 9), (12, 13)]:
        cid = fact("S2", [a, b], f"{ROWS[a - 1][0]} і {ROWS[b - 1][0]} одружилися.")
        link("spouses", a, b, [cid], "Оповідачка назвала обох із подружжя.")
    fact("S3", [1], "Лада Зорецвіт відкрила майстерню ручного ткацтва у 2004 році.")
    weaving = fact("S3", [4, 2], "Мальва Траволист навчила доньку Руту ткати рушники.")
    note = fact("S2", [12], "Устина Траволист згадує доньку Мальву без дати народження.")
    initial = fact("S3", [14], "Під зразком тканини стоїть підпис «Мальва Т.».")
    link("parent_child", 4, 2, [births[2], weaving], "У книзі лише ініціал матері. В альбомі названо Мальву та її доньку Руту.",
         "accepted_working", "Знайти повне ім’я матері в акті про народження Рути.")
    link("parent_child", 12, 4, [note, births[4]], "Збігаються ім’я доньки та прізвище. Рік у розповіді відсутній.",
         "candidate", "Перевірити ім’я матері у повному записі про народження Мальви.")
    link("identity", 4, 14, [initial, weaving], "Збігаються ім’я й початкова літера прізвища.",
         "candidate", "Зіставити підпис із підписаними роботами Мальви Траволист.")

    for p in people:
        p["claim_ids"] = [c["id"] for c in claims if p["id"] in c["subject_person_ids"]]
        p["link_ids"] = [x["id"] for x in links if p["id"] in x["person_ids"]]
    page = draw_page(table, font) if font else None
    root.mkdir()
    data = root / "data"
    data.mkdir()
    (root / "transcripts").mkdir()
    for sid, title in docs.items():
        path = root / "transcripts" / f"{sid}.txt"
        rows = [c["text_as_written"] for c in claims if c["source_id"] == sid]
        path.write_text(DEMO + "\n" + "".join(f"{n}. {v}\n" for n, v in enumerate(rows, 1)), encoding="utf-8")
        files = [(path, "synthetic_text")]
        if page is not None and sid == "S1":
            (root / "originals").mkdir()
            image = root / "originals/S1.png"
            page.save(image)
            files.append((image, "synthetic_visualization"))
        sources.append(dict(id=sid, title=title, kind="family_testimony" if sid == "S2" else "original_record",
                            provenance=DEMO, locator="Аркуш 1",
                            files=[dict(path=f.relative_to(root).as_posix(), role=role, provenance=DEMO,
                                        received_at=DATE, sha256=hashlib.sha256(f.read_bytes()).hexdigest(),
                                        bytes=f.stat().st_size) for f, role in files]))
    for name, records in (("format", {"schema_version": 1}), ("people", people), ("claims", claims),
                          ("sources", sources), ("links", links)):
        (data / f"{name}.json").write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for name in ("searches", "corrections"):
        (data / f"{name}.jsonl").touch()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="Папка, якої ще немає")
    parser.add_argument("--image", action="store_true", help="Створити також PNG за допомогою Pillow")
    parser.add_argument("--font", type=Path, help="TTF із кирилицею для --image")
    args = parser.parse_args()
    if args.image != bool(args.font):
        parser.error("Для створення зображення вкажіть разом --image і --font.")
    try:
        build(args.destination, args.font)
    except FileExistsError:
        parser.error("Папка вже існує. Виберіть нову.")
    except (ImportError, OSError) as exc:
        parser.error(str(exc))
