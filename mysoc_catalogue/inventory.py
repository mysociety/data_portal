"""
Build searchable resource, field and recipe records without inferring publisher metadata.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin

from pydantic import BaseModel, Field

from .releases import Resource, Source


class Table(BaseModel):
    id: str
    package: str
    version: str
    title: str
    description: str
    page_url: str
    descriptor_url: str
    details: str
    download_url: str
    format: str
    parquet_url: str | None
    view_name: str | None
    row_count: int | None
    columns: list[str]
    pinned_descriptor_url: str
    pinned_download_url: str
    pinned_parquet_url: str | None
    use_for: list[str]
    primary_key: list[str]
    dataset_url: str
    anchor: str


class Column(BaseModel):
    resource_id: str
    view_name: str | None
    version: str
    pinned_descriptor_url: str
    field_name: str
    field_type: str
    title: str | None
    description: str | None
    concept: str | None
    concept_url: str | None
    scheme: str | None
    role: str | None
    multiple: bool | None
    separator: str | None
    units: str | None


class ForeignKey(BaseModel):
    resource_id: str
    fields: list[str]
    target_resource_id: str
    target_fields: list[str]
    version: str


class Recipe(BaseModel):
    question: str
    caveat: str | None = None
    sql: str
    minimum_rows: int = Field(default=1, ge=1)
    id: str | None = None
    package: str | None = None
    version: str | None = None
    views: list[str] = []
    dialect: str | None = None
    result_grain: str | None = None
    pinned_descriptor_url: str | None = None
    origin: str = "portal"


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9_]", "", re.sub(r"[- .]", "_", value.lower()))
    if not slug:
        raise ValueError(f"Invalid identifier {value!r}")
    return slug


def as_list(value: list[str] | str) -> list[str]:
    return [value] if isinstance(value, str) else value


def describe_table(source: Source, resource: Resource) -> Table:
    package = source.package
    url = urljoin(source.descriptor, resource.path)
    if not url.startswith(source.descriptor.rsplit("/", 1)[0] + "/"):
        raise ValueError(f"Expected a package-local resource, got {url}")
    sibling = str(Path(resource.path).with_suffix(".parquet"))
    parquet = source.release.files.get(sibling)
    anchor = slugify(resource.name)
    return Table(
        id=f"{source.repository}/{package.name}/{resource.name}",
        package=package.title,
        version=package.version,
        title=resource.title,
        description=resource.description,
        page_url=source.page,
        descriptor_url=source.descriptor,
        details=f"{slugify(package.name)}.json",
        download_url=url,
        format=resource.format,
        parquet_url=urljoin(source.descriptor, sibling) if parquet else None,
        view_name=f"{slugify(package.name)}.{anchor}" if parquet else None,
        row_count=resource.custom.get("row_count"),
        columns=[field["name"] for field in resource.table_schema["fields"]],
        pinned_descriptor_url=source.pinned("datapackage.json"),
        pinned_download_url=source.pinned(resource.path),
        pinned_parquet_url=parquet.url if parquet else None,
        use_for=resource.custom.get("use_for", []),
        primary_key=as_list(resource.table_schema.get("primaryKey", [])),
        dataset_url=f"/datasets/{source.slug}/",
        anchor=anchor,
    )


def describe_fields(
    table: Table, resource: Resource, concepts: dict[str, str]
) -> list[Column]:
    columns = []
    for field in resource.table_schema["fields"]:
        custom = field.get("custom", {})
        concept = custom.get("concept")
        identifier = custom.get("identifier", {})
        units = (
            field.get("units")
            or field.get("unit")
            or custom.get("units")
            or custom.get("unit")
        )
        columns.append(
            Column(
                resource_id=table.id,
                view_name=table.view_name,
                version=table.version,
                pinned_descriptor_url=table.pinned_descriptor_url,
                field_name=field["name"],
                field_type=field["type"],
                title=field.get("title"),
                description=field.get("description"),
                concept=concept,
                concept_url=concepts.get(concept),
                scheme=identifier.get("scheme"),
                role=identifier.get("role"),
                multiple=identifier.get("multiple"),
                separator=identifier.get("separator"),
                units=str(units) if units is not None else None,
            )
        )
    return columns


def foreign_keys(table: Table, resource: Resource) -> list[ForeignKey]:
    keys = []
    for key in resource.table_schema.get("foreignKeys", []):
        ref = key["reference"]
        target = ref.get("resource")
        keys.append(
            ForeignKey(
                resource_id=table.id,
                fields=as_list(key["fields"]),
                target_resource_id=table.id.rsplit("/", 1)[0] + "/" + target
                if target
                else table.id,
                target_fields=as_list(ref["fields"]),
                version=table.version,
            )
        )
    return keys


def published_recipes(sources: list[Source], reviewed: list[Recipe]) -> list[Recipe]:
    """
    Store examples as data. A publisher cannot set its own trust or release information.
    """
    result = list(reviewed)
    seen = {recipe.question.strip().casefold() for recipe in reviewed}
    for source in sources:
        for item in source.package.custom.get("recipes", []):
            recipe = Recipe.model_validate(item)
            if recipe.question.strip().casefold() in seen:
                continue
            recipe.package = source.package.name
            recipe.version = source.package.version
            recipe.origin = "publisher"
            recipe.pinned_descriptor_url = source.pinned("datapackage.json")
            if recipe.id:
                recipe.id = f"{recipe.package}/{recipe.id}"
            result.append(recipe)
    return result
