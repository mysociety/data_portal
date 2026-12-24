"""
Import Data Packages for Jekyll and generate the DuckDB and JSON catalogues.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

from .catalogue import build_catalogue
from .inventory import Recipe
from .releases import Source, fetch_repository
from .site_data import write_site_data

yaml = YAML(typ="rt")


def fetch_sources() -> list[Source]:
    sources = []
    config = yaml.load(Path("_data/datapackages.yaml"))
    for domain, repositories in config["domains"].items():
        for repository in repositories:
            base = f"https://{domain}/{repository}"
            sources.extend(fetch_repository(base, repository))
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


def main() -> None:
    """
    Refresh the catalogue and generated pages from the portal repository root.
    """
    sources = fetch_sources()
    recipes = [
        Recipe.model_validate(item)
        for item in yaml.load(Path(__file__).with_name("recipes.yaml"))
    ]
    build_catalogue(sources, recipes, Path("duck"))
    write_site_data(Path("duck/catalogue"), Path("_data/discovery.json"))
    for source in sources:
        create_yaml_from_datapackage(source)


if __name__ == "__main__":
    main()
