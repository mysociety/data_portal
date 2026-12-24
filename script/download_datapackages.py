"""
Import Data Packages for Jekyll and generate the DuckDB and JSON catalogues.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.request import urlopen

from bs4 import BeautifulSoup
from catalogue import Package, Recipe, Source, build_catalogue
from ruamel.yaml import YAML

yaml = YAML(typ="rt")


def get_datapackages_from_front_page(url: str) -> list[str]:
    with urlopen(url, timeout=60) as response:
        soup = BeautifulSoup(response, "html.parser")
    heading = soup.find("h2", string="Datasets")
    listing = heading.find_next("ul") if heading else None
    if not listing or not listing.find("a"):
        raise ValueError(f"No datasets found at {url}")
    packages = [
        link["href"].rstrip("/").split("/")[-2]
        for link in listing.select("li a[href*='/datasets/']")
        if link["href"].rstrip("/").endswith("/latest")
    ]

    if not packages:
        raise ValueError(f"No latest package links at {url}")
    return packages


def fetch_sources() -> list[Source]:
    sources = []
    config = yaml.load(Path("_data/datapackages.yaml"))
    for domain, repositories in config["domains"].items():
        for repository in repositories:
            base = f"https://{domain}/{repository}"
            for name in get_datapackages_from_front_page(base):
                url = f"{base}/data/{name}/latest/datapackage.json"
                print(f"Reading {url}", flush=True)
                with urlopen(url, timeout=60) as response:
                    package = Package.model_validate_json(response.read())
                if package.name != name:
                    raise ValueError(f"Unexpected package name at {url}")
                sources.append(
                    Source(repository=repository, base_url=base, package=package)
                )
    return sources


def create_yaml_from_datapackage(source: Source) -> None:
    package = source.package
    path = Path(f"_datasets/{source.repository}_{package.name}.md")
    data: dict[str, Any] = {"schema": "default"}
    if path.exists():
        data = yaml.load(path.read_text().split("---", 2)[1])
    data["title"] = package.title
    data["notes"] = package.description
    data["more_info"] = source.page
    data["resources"] = [
        {"name": resource.title, "url": source.page, "format": "info"}
        for resource in package.resources
    ]
    corrections = {
        "UK Local data": "UK Local Authority data",
        "LSOA": "Small Area (LSOA) data",
    }
    keywords = package.keywords + data.get("category", [])
    data["category"] = sorted({corrections.get(k, k) for k in keywords})
    with path.open("w") as stream:
        stream.write("---\n")
        yaml.dump(data, stream)
        stream.write("---\n")


if __name__ == "__main__":
    sources = fetch_sources()
    recipes = [
        Recipe.model_validate(item) for item in yaml.load(Path("script/recipes.yaml"))
    ]
    build_catalogue(sources, recipes, Path("duck"))
    for source in sources:
        create_yaml_from_datapackage(source)
