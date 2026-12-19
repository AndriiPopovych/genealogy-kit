#!/usr/bin/env python3
"""Встановлює перевірений ZIP у нову папку. Потрібна лише стандартна бібліотека."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import shutil
import stat
from urllib.request import urlopen
import zipfile

SITE = "https://rodovid.popovych.dev/"
LIMIT = 64 * 1024 * 1024


def download(name, limit):
    with urlopen(SITE + name, timeout=45) as response:
        if not response.geturl().startswith("https://"):
            raise ValueError("Потрібне HTTPS-з’єднання.")
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Перевищено ліміт розміру пакета.")
    return data


def unpack(data, checksum, target):
    if hashlib.sha256(data).hexdigest() != checksum.lower():
        raise ValueError("SHA-256 архіву не збігається. Встановлення зупинено.")
    target = Path(target)
    if target.exists() or target.is_symlink():
        raise FileExistsError("Папка вже існує. Збережіть її й виберіть нове ім’я.")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = archive.infolist()
        if len(files) > 4096 or sum(item.file_size for item in files) > LIMIT:
            raise ValueError("Завеликий вміст ZIP.")
        names = set()
        for item in files:
            name = item.filename.rstrip("/")
            path = PurePosixPath(name)
            if (not path.parts or path.is_absolute() or ".." in path.parts or
                    str(path) != name or "\\" in name or ":" in name or
                    any(part.endswith((" ", ".")) for part in path.parts) or
                    stat.S_ISLNK(item.external_attr >> 16) or name.casefold() in names or
                    path.parts[0].casefold() in {".git", ".agents", ".claude", ".codex", ".mcp.json"}):
                raise ValueError("Неприпустимий шлях у ZIP.")
            names.add(name.casefold())
        manifest = json.loads(archive.read("KIT_FILES.json"))
        expected = {"KIT_FILES.json"}
        for row in manifest["files"]:
            name = row.get("destination", row["path"])
            if name in expected or hashlib.sha256(archive.read(name)).hexdigest() != row["sha256"]:
                raise ValueError("Порушено цілісність файла " + name)
            expected.add(name)
        required = {"AGENTS.md", "START_PROMPT.md", "INTAKE.md", "state/current.md", "VERSION"}
        if expected != {i.filename for i in files if not i.is_dir()} or not required <= expected:
            raise ValueError("Склад архіву не відповідає комплекту.")
        if archive.read("VERSION").decode().strip() != manifest["version"]:
            raise ValueError("Версія не відповідає маніфесту.")
        target.mkdir(mode=0o700)
        try:
            for item in files:
                path = target / item.filename
                if item.is_dir():
                    path.mkdir(parents=True, exist_ok=True)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open("xb") as out:
                        out.write(archive.read(item))
        except BaseException:
            shutil.rmtree(target)
            raise
    return manifest["version"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", default="Rodovid", type=Path, help="Нова папка родини")
    parser.add_argument("--archive", type=Path, help="Локальний ZIP для встановлення без мережі")
    parser.add_argument("--sha256", help="Очікуваний SHA-256 ZIP")
    args = parser.parse_args()
    if args.archive and not args.sha256:
        parser.error("Для локального ZIP вкажіть --sha256.")
    try:
        if args.folder.exists() or args.folder.is_symlink():
            raise FileExistsError("Цей шлях уже існує. Виберіть іншу назву або продовжте наявне дослідження.")
        checksum = args.sha256 or download("genealogy-kit.zip.sha256", 256).decode("ascii").strip()
        data = args.archive.read_bytes() if args.archive else download("genealogy-kit.zip", LIMIT)
        version = unpack(data, checksum, args.folder)
    except (OSError, ValueError, zipfile.BadZipFile, KeyError, TypeError) as error:
        parser.exit(1, f"Не встановлено. {error}\n")
    print(f"genealogy-kit {version} · {args.folder.resolve()}\n"
          "Для нової родини прочитайте START_PROMPT.md. Для оновлення наявного проєкту "
          "скористайтеся guide/upgrade.md із цього випуску. Якщо замовлено перевидання, "
          "продовжте в папці родини за guide/pdf_reports.md.")


if __name__ == "__main__":
    main()
