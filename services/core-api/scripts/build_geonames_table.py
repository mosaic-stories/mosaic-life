#!/usr/bin/env python
"""Build the offline town table used to name the place a photo was taken.

Usage:
    cd services/core-api
    uv run python scripts/build_geonames_table.py [--output PATH]

Downloads ``cities15000``, ``admin1CodesASCII`` and ``countryInfo`` from GeoNames
(https://download.geonames.org/export/dump/), keeps name, region, country and
coordinates, and writes ``app/data/geonames/towns.tsv.gz``. The file starts with
``#`` header lines recording the source, the licence (CC BY 4.0) and the date it
was built. Downloads go to a temporary directory that is removed afterwards, and
nothing in them is executed. The output is committed to the repository.
"""

import argparse
import csv
import gzip
import io
import tempfile
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path

BASE_URL = "https://download.geonames.org/export/dump/"
DEFAULT_OUTPUT = (
    Path(__file__).resolve().parent.parent
    / "app"
    / "data"
    / "geonames"
    / "towns.tsv.gz"
)
COLUMNS = ("name", "region", "country", "lat", "lon")


def _download(name: str, directory: Path) -> Path:
    target = directory / name
    request = urllib.request.Request(
        BASE_URL + name, headers={"User-Agent": "mosaic-life-table-build"}
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        target.write_bytes(response.read())
    return target


def _read_countries(path: Path) -> dict[str, str]:
    countries: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) > 4:
            countries[parts[0]] = parts[4]
    return countries


def _read_regions(path: Path) -> dict[str, str]:
    regions: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0]:
            regions[parts[0]] = parts[1]
    return regions


def build(output: Path) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        cities_zip = _download("cities15000.zip", directory)
        regions = _read_regions(_download("admin1CodesASCII.txt", directory))
        countries = _read_countries(_download("countryInfo.txt", directory))
        with zipfile.ZipFile(cities_zip) as archive:
            cities_text = archive.read("cities15000.txt").decode("utf-8")

    rows: list[tuple[str, str, str, str, str]] = []
    for line in cities_text.splitlines():
        parts = line.split("\t")
        if len(parts) < 11:
            continue
        name, lat, lon, cc, admin1 = parts[1], parts[4], parts[5], parts[8], parts[10]
        country = countries.get(cc, "")
        if not name or not country:
            continue
        region = regions.get(f"{cc}.{admin1}", "")
        # Round to 3 decimals (about 100 m); finer detail is not needed.
        rows.append((name, region, country, f"{float(lat):.3f}", f"{float(lon):.3f}"))
    rows.sort(key=lambda r: (float(r[3]), float(r[4])))

    buffer = io.StringIO()
    today = datetime.now(UTC).date().isoformat()
    buffer.write(
        f"# source: GeoNames cities15000, admin1CodesASCII, countryInfo ({BASE_URL})\n"
    )
    buffer.write("# licence: CC BY 4.0 https://creativecommons.org/licenses/by/4.0/\n")
    buffer.write(f"# downloaded: {today}\n")
    buffer.write("\t".join(COLUMNS) + "\n")
    writer = csv.writer(buffer, delimiter="\t", lineterminator="\n")
    writer.writerows(rows)

    output.parent.mkdir(parents=True, exist_ok=True)
    # mtime=0 keeps the gzip bytes stable for identical input.
    with (
        output.open("wb") as raw,
        gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, compresslevel=9) as gz,
    ):
        gz.write(buffer.getvalue().encode("utf-8"))
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    count = build(args.output)
    print(f"wrote {count} towns to {args.output}")


if __name__ == "__main__":
    main()
