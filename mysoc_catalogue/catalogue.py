"""
Generate the static discovery index and DuckDB metadata from one package snapshot.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import duckdb
from pydantic import BaseModel, Field

from .council_joins import Relationship, council_relationships
from .inventory import (
    Column,
    ForeignKey,
    Recipe,
    Table,
    describe_fields,
    describe_table,
    foreign_keys,
    published_recipes,
    slugify,
)
from .releases import Source


class Catalogue(BaseModel):
    schema_version: int = 2
    field_guide_url: str = "https://data.mysociety.org/fields.json"
    field_inventory_url: str = "https://data.mysociety.org/duck/catalogue/fields.json"
    foreign_keys: list[ForeignKey]
    identifier_guide_url: str = "https://data.mysociety.org/identifiers.json"
    resources: list[Table] = Field(min_length=1)
    relationships: list[Relationship]
    recipes: list[Recipe] = Field(min_length=1)


def create_view(db: duckdb.DuckDBPyConnection, table: Table) -> None:
    if table.view_name and table.pinned_parquet_url:
        schema, view = table.view_name.split(".")
        db.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        url = table.pinned_parquet_url.replace("'", "''")
        db.execute(f"""CREATE VIEW "{schema}"."{view}" AS SELECT * FROM '{url}'""")


def store_rows(
    db: duckdb.DuckDBPyConnection,
    name: str,
    rows: Sequence[BaseModel],
    model: type[BaseModel],
) -> None:
    """
    Mirror the JSON model in DuckDB without inferring types from example values.
    """
    types = {
        str: "VARCHAR",
        str | None: "VARCHAR",
        int: "BIGINT",
        int | None: "BIGINT",
        list[str]: "VARCHAR[]",
        bool | None: "BOOLEAN",
        float | None: "DOUBLE",
    }
    fields = model.model_fields
    columns = ", ".join(
        f'"{key}" {types[field.annotation]}' for key, field in fields.items()
    )
    db.execute(f"CREATE TABLE catalogue.{name} ({columns})")
    if not rows:
        return
    placeholders = ", ".join("?" for _ in fields)
    db.executemany(
        f"INSERT INTO catalogue.{name} VALUES ({placeholders})",
        [list(row.model_dump().values()) for row in rows],
    )


def build_catalogue(sources: list[Source], recipes: list[Recipe], output: Path) -> None:
    """
    Bind remote views and check examples before replacing the published database.
    """
    details = output / "catalogue"
    details.mkdir(parents=True, exist_ok=True)
    names = [slugify(s.package.name) for s in sources]
    if len(set(names)) != len(names) or {"index", "catalogue", "fields"}.intersection(
        names
    ):
        raise ValueError("Duplicate or reserved package name")
    tables = [describe_table(s, r) for s in sources for r in s.package.resources]
    concepts = {
        key: item["url"]
        for key, item in json.loads(Path("fields.json").read_text())["fields"].items()
        if item.get("url")
    }
    columns: list[Column] = []
    keys: list[ForeignKey] = []
    resources = (r for s in sources for r in s.package.resources)
    for table, resource in zip(tables, resources, strict=True):
        columns.extend(describe_fields(table, resource, concepts))
        keys.extend(foreign_keys(table, resource))
    temporary = output / "build.db"
    temporary.unlink(missing_ok=True)
    with duckdb.connect(str(temporary)) as db:
        for table in tables:
            create_view(db, table)
        # Fetch the small council tables in full to avoid inconsistent HTTP range responses.
        db.execute("LOAD httpfs; SET force_download = true")
        catalogue = Catalogue(
            resources=tables,
            foreign_keys=keys,
            relationships=council_relationships(db),
            recipes=published_recipes(sources, recipes),
        )
        by_view = {t.view_name: t for t in tables}
        for edge in catalogue.relationships:
            edge.source_version = by_view[edge.source_view].version
            edge.target_version = by_view[edge.target_view].version
        # Only execute reviewed SQL from the portal repository.
        for recipe in recipes:
            if len(db.execute(recipe.sql).fetchall()) < recipe.minimum_rows:
                raise ValueError(f"Too few results for {recipe.question}")
        db.execute("CREATE SCHEMA catalogue")
        store_rows(db, "resources", catalogue.resources, Table)
        store_rows(db, "relationships", catalogue.relationships, Relationship)
        store_rows(db, "recipes", catalogue.recipes, Recipe)
        store_rows(db, "fields", columns, Column)
        store_rows(db, "foreign_keys", keys, ForeignKey)
    (details / "fields.json").write_text(
        json.dumps([c.model_dump() for c in columns], ensure_ascii=False)
    )
    for name, source in zip(names, sources, strict=True):
        (details / f"{name}.json").write_bytes(source.raw)
    (details / "index.json").write_text(catalogue.model_dump_json(indent=2))
    temporary.replace(output / "mysoc.db")
