"""
Get the open-data VerBindungen datasets (BMDV FuE 97.421/2019) into
``eqasim-data/data/verbindungen/``.

Source / provenance
-------------------
VerBindungen Abschlussbericht v1.3 (Dec 2024), data products chapter 6.
Published under the mobilithek open-data licence ``LICENSE_FREE_USE_OPEN_DATA``;
reference date of all tables is 31.12.2019 (Gebietsstand 31.12.2019).

Since 2026-11-12 the ministry offers one zip package (0.63 GB) instead of single
files, and the addresses of the single files answer 403. This script downloads the
package, or takes the one that ``scripts/fetch_input_data.py`` or a person put into
the folder, and unpacks the files the pipeline uses. Compared on 2026-12-24: the
tables and the members of the zone geometry are byte-identical to the former single files.

Files it writes:

- ``Shapefiles_VerBindungen_Zellen.zip``   cell geometry (EPSG:4326) + AGS; the
  package holds its members loose, so the script packs them again (uncompressed,
  so that the result does not depend on the zlib version)
- ``QZM-Berufspendler-VerBindungen-Verkehrszellen.csv``  primary OD reference
- ``SvBaGeB_Statisch_WO_Verkehrszellen.csv``   workers at home per cell
- ``SvBaGeB_Statisch_AO_Verkehrszellen.csv``   workers at workplace per cell
- ``SvBaGeB_Relationen_WO_AO_Verkehrszellen.csv``  OD with breakdowns (not
  consumed by the pipeline yet; kept for later segment checks)
- ``QZM-Berufspendler-VerBindungen-Verkehrszellen-Einpendler-Ausland.csv``
  foreign in-commuters (not consumed yet)

The package stays in the folder; nothing reads it afterwards, so it may be deleted.

Usage
-----
    python scripts/download_verbindungen.py
    python scripts/download_verbindungen.py --force
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import os
import pathlib
import shutil
import sys
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from fetch_input_data import DownloadError, download  # noqa: E402  (needs the scripts folder on sys.path)

OFFER_ID = "1056921728466194432"
PACKAGE_NAME = "VerBindungen_Datens\u00e4tze_2019.zip"
PACKAGE_URL = (f"https://mobilithek.info/mdp-api/files/aux/{OFFER_ID}/"
               "VerBindungen_Datens%C3%A4tze_2019.zip")
PACKAGE_SHA256 = "d51e2956552f9352796130b2715d91c7b5104c622d26ea0a32f7091f32cdc00b"

SHAPE_ZIP = "Shapefiles_VerBindungen_Zellen.zip"
SHAPE_MEMBERS = tuple(f"verbindungen-verkehrszellen.{suffix}"
                      for suffix in ("cpg", "dbf", "prj", "qmd", "shp", "shx"))
_FIXED_ZIP_DATE = (2024, 8, 29, 17, 32, 0)  # date of the members in the package; keeps the hash stable

# file -> accepted SHA-256 values. The zone archive has two: as packed here, and as
# the ministry offered it before 2026-11-12 (same members, other compression).
FILES: dict[str, tuple[str, ...]] = {
    SHAPE_ZIP: ("763a5c75e7beb003a37f247d1fead836d6875ab54a8e4cf27712319db4fd26e0",
                "b106a53e39987de27535e23b6fe009762b2b242555e7f8d473b20309991a56a5"),
    "QZM-Berufspendler-VerBindungen-Verkehrszellen.csv":
        ("272ff63c97877e06c318a71c249a59ff6846e80d20d295f6187ca065c59c6995",),
    "SvBaGeB_Statisch_WO_Verkehrszellen.csv":
        ("90c531e8d237f529779a164bc53b0d400c0ddc01ffd0b6796f60350496c7a60f",),
    "SvBaGeB_Statisch_AO_Verkehrszellen.csv":
        ("4e1a0b5e1de208315a5bc6ee61ceb7f5d45d7c12f03d7f95cc822da84ed74d07",),
    "SvBaGeB_Relationen_WO_AO_Verkehrszellen.csv":
        ("24c61007037bc77bdc93f08785c403929d7f4ea3147ec3f00e56d975f5784dd9",),
    "QZM-Berufspendler-VerBindungen-Verkehrszellen-Einpendler-Ausland.csv":
        ("7727a2f7223d880d417d95d8620ef8e791acaf763983b716d5ff1235c8bfe6db",),
}

PROVENANCE_NAME = "PROVENANCE.md"


def _sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def needs_unpacking(path: str, accepted: tuple[str, ...], force: bool) -> bool:
    """Whether *path* is missing, differs from every accepted version, or ``force`` is set."""
    return force or not os.path.exists(path) or _sha256_of(path) not in accepted


def unpack(package: zipfile.ZipFile, filename: str, target: str) -> None:
    """Write one file of the package to *target*; the zone archive is packed from its loose members."""
    part = target + ".part"
    try:
        if filename == SHAPE_ZIP:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED) as archive:
                for member in SHAPE_MEMBERS:
                    info = zipfile.ZipInfo(member, _FIXED_ZIP_DATE)
                    info.create_system = 0  # the same bytes on Windows and Linux
                    archive.writestr(info, package.read(member))
        else:
            with package.open(filename) as source, open(part, "wb") as out:
                shutil.copyfileobj(source, out, 1 << 20)
        os.replace(part, target)
    finally:
        if os.path.exists(part):
            os.unlink(part)


def render_provenance(entries: list[dict]) -> str:
    """Render PROVENANCE.md content for the unpacked files."""
    lines = [
        "# VerBindungen data provenance",
        "",
        "Source: VerBindungen research project (BMDV FuE 97.421/2019),",
        "Abschlussbericht v1.3 (Dec 2024), data products chapter 6.",
        "Publisher: Bundesministerium fuer Digitales und Verkehr (BMDV) via",
        "mobilithek.info. Licence: LICENSE_FREE_USE_OPEN_DATA.",
        "Reference date of all tables: 31.12.2019 (Gebietsstand 31.12.2019).",
        "Files keep their original upstream names for traceability.",
        "Written by scripts/download_verbindungen.py.",
        "",
        f"Package (mobilithek offer {OFFER_ID}): {PACKAGE_URL}",
        "",
        "| filename | sha256 | size (bytes) | checked at |",
        "|---|---|---|---|",
    ]
    for e in entries:
        lines.append(f"| {e['filename']} | {e['sha256']} | {e['size_bytes']} | {e['checked_at']} |")
    return "\n".join(lines) + "\n"


def _open_package(dest: str) -> zipfile.ZipFile:
    """The verified package in *dest*, downloaded first when it is missing or another version."""
    path = os.path.join(dest, PACKAGE_NAME)
    if not os.path.exists(path) or _sha256_of(path) != PACKAGE_SHA256:
        print(f"  GET  {PACKAGE_URL}\n  ->   {path}")
        sha256, _ = download(PACKAGE_URL, pathlib.Path(path))
        if sha256 != PACKAGE_SHA256:
            # The files below are checked one by one, so another package with the same tables still works.
            print(f"  WARN  {PACKAGE_NAME} differs from the version checked on 2026-12-24 (SHA-256 {sha256})")
    return zipfile.ZipFile(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dest", default=os.path.join("eqasim-data", "data", "verbindungen"))
    parser.add_argument("--force", action="store_true", help="unpack all files again")
    args = parser.parse_args(argv)

    os.makedirs(args.dest, exist_ok=True)
    wanted = [name for name, accepted in FILES.items()
              if needs_unpacking(os.path.join(args.dest, name), accepted, args.force)]
    failures = 0
    if wanted:
        try:
            with _open_package(args.dest) as package:
                for name in wanted:
                    try:
                        unpack(package, name, os.path.join(args.dest, name))
                    except KeyError as error:
                        print(f"  ERROR {name}: not in the package ({error})", file=sys.stderr)
        except (DownloadError, zipfile.BadZipFile) as error:
            print(f"  ERROR {PACKAGE_NAME}: {error}", file=sys.stderr)

    entries = []
    for name, accepted in FILES.items():
        target = os.path.join(args.dest, name)
        actual = _sha256_of(target) if os.path.exists(target) else None
        if actual not in accepted:
            print(f"  ERROR {name}: " + ("missing" if actual is None else
                  f"SHA-256 mismatch, expected one of {list(accepted)}, got {actual}"), file=sys.stderr)
            failures += 1
            continue
        size = os.path.getsize(target)
        print(f"  OK    {name} ({size:,} B)")
        # UTC so the provenance record is unambiguous across the dev machine and the run server.
        entries.append(dict(filename=name, sha256=actual, size_bytes=size,
                            checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")))

    provenance_path = os.path.join(args.dest, PROVENANCE_NAME)
    with open(provenance_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_provenance(entries))
    print(f"  WROTE {provenance_path}")
    if failures:
        print(f"Done with {failures} failure(s).", file=sys.stderr)
        return 2
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
