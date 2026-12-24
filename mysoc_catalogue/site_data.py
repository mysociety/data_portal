"""
Prepare the package dictionaries and reviewed council links for Jekyll.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlparse

from pydantic import BaseModel, TypeAdapter

from .catalogue import Catalogue
from .council_joins import CURRENT, FUTURE, Relationship
from .inventory import Column, ForeignKey, Table
from .releases import Package


class PageTable(BaseModel):
    table: Table
    fields: list[Column]
    keys: list[ForeignKey]
    joins: list[Relationship]
    council_fields: list[Column]
    roles: list[str]
    period: str | None


class Dataset(BaseModel):
    title: str
    publisher: str
    topics: list[str]
    tables: list[PageTable]
    has_tasks: bool
    has_councils: bool


def write_site_data(directory: Path, output: Path) -> None:
    catalogue = Catalogue.model_validate_json((directory / "index.json").read_bytes())
    inventory = TypeAdapter(list[Column]).validate_json(
        (directory / "fields.json").read_bytes()
    )
    vocabulary = json.loads(Path("fields.json").read_text())["fields"]
    identifier_guide = json.loads(Path("identifiers.json").read_text())["schemes"]
    for concept in vocabulary.values():
        default = concept.get("custom", {}).get("identifier")
        if (
            default
            and default["role"] not in identifier_guide[default["scheme"]]["roles"]
        ):
            raise ValueError(f"Unknown identifier role for {concept['title']}")
    council = vocabulary["mysoc:local-authority-code"]
    packages: dict[str, Dataset] = {}
    descriptors: dict[str, Package] = {}
    for table in catalogue.resources:
        if table.dataset_url not in packages:
            package = Package.model_validate_json(
                (directory / table.details).read_bytes()
            )
            descriptors[table.dataset_url] = package
            authors = [
                a["title"]
                for a in getattr(package, "contributors", [])
                if a.get("role") == "author"
            ]
            packages[table.dataset_url] = Dataset(
                title=package.title,
                publisher=", ".join(authors) or table.id.split("/")[0],
                topics=package.keywords,
                tables=[],
                has_tasks=False,
                has_councils=False,
            )
        dataset = packages[table.dataset_url]
        package = descriptors[table.dataset_url]
        fields = [f for f in inventory if f.resource_id == table.id]
        for field in fields:
            if field.concept_url:
                field.concept_url = urlparse(field.concept_url).path
        joins = [
            j
            for j in catalogue.relationships
            if j.source_view == table.view_name
            and j.target_view in {CURRENT, FUTURE}
            and j.source_version
            and j.target_version
        ]
        related = [
            f
            for f in fields
            if f.concept == "mysoc:local-authority-code"
            or f.scheme == "mysoc:local-authority"
            or any(j.source_column == f.field_name for j in joins)
        ]
        resource = next(
            r for r in package.resources if r.name == table.id.split("/")[-1]
        )
        dataset.tables.append(
            PageTable(
                table=table,
                fields=fields,
                keys=[k for k in catalogue.foreign_keys if k.resource_id == table.id],
                joins=joins,
                council_fields=related,
                roles=sorted({f.role for f in related if f.role}),
                period=resource.custom.get("period") or package.custom.get("period"),
            )
        )
        dataset.has_tasks |= bool(table.use_for)
        dataset.has_councils |= bool(related)
    output.write_text(
        json.dumps(
            {
                "packages": {url: p.model_dump() for url, p in packages.items()},
                "councils": [
                    p.model_dump() for p in packages.values() if p.has_councils
                ],
                "concepts": vocabulary,
                "council": council,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    write_site_data(Path("duck/catalogue"), Path("_data/discovery.json"))
