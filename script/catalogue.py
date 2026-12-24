"""
Generate the static discovery index and DuckDB metadata from one package snapshot.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import duckdb
from council_joins import Relationship, council_relationships
from pydantic import BaseModel, ConfigDict, Field


class Resource(BaseModel):
    name: str
    title: str
    path: str
    description: str = ""
    format: str
    table_schema: dict[str, Any] = Field(alias="schema")
    custom: dict[str, Any] = {}
    model_config = ConfigDict(extra="allow")


class Package(BaseModel):
    name: str
    title: str
    version: str
    description: str
    keywords: list[str] = []
    licenses: list[dict[str, Any]] = []
    resources: list[Resource]
    model_config = ConfigDict(extra="allow")


class Source(BaseModel):
    repository: str
    base_url: str
    package: Package

    @property
    def page(self) -> str:
        return f"{self.base_url}/datasets/{self.package.name}/latest"

    @property
    def descriptor(self) -> str:
        return f"{self.base_url}/data/{self.package.name}/latest/datapackage.json"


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


class Recipe(BaseModel):
    question: str
    caveat: str
    sql: str
    minimum_rows: int = Field(default=1, ge=1)


class Catalogue(BaseModel):
    schema_version: int = 1
    identifier_guide_url: str = "https://data.mysociety.org/identifiers.json"
    resources: list[Table] = Field(min_length=1)
    relationships: list[Relationship]
    recipes: list[Recipe] = Field(min_length=1)


def slugify(value: str) -> str:
    """
    Keep the original DuckDB identifiers, including dots converted to underscores.
    """
    slug = re.sub(r"[^a-z0-9_]", "", re.sub(r"[- .]", "_", value.lower()))
    if not slug:
        raise ValueError(f"Invalid identifier {value!r}")
    return slug


def describe_table(source: Source, resource: Resource) -> Table:
    package = source.package
    url = urljoin(source.descriptor, resource.path)
    if not url.startswith(source.descriptor.rsplit("/", 1)[0] + "/"):
        raise ValueError(f"Expected a package-local resource, got {url}")
    parquet = None
    view = None
    if (
        resource.format == "parquet"
        or source.repository != "scotland-climate-projects-data"
    ):
        parquet = url.rsplit(".", 1)[0] + ".parquet"
        view = f"{slugify(package.name)}.{slugify(resource.name)}"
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
        parquet_url=parquet,
        view_name=view,
        row_count=resource.custom.get("row_count"),
        columns=[field["name"] for field in resource.table_schema["fields"]],
    )


def create_view(db: duckdb.DuckDBPyConnection, table: Table) -> None:
    if table.view_name and table.parquet_url:
        schema, view = table.view_name.split(".")
        db.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        url = table.parquet_url.replace("'", "''")
        db.execute(f"""CREATE VIEW "{schema}"."{view}" AS SELECT * FROM '{url}'""")


def store_rows(
    db: duckdb.DuckDBPyConnection, name: str, rows: Sequence[BaseModel]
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
    }
    fields = type(rows[0]).model_fields
    columns = ", ".join(
        f'"{key}" {types[field.annotation]}' for key, field in fields.items()
    )
    db.execute(f"CREATE TABLE catalogue.{name} ({columns})")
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
    if len(set(names)) != len(names) or {"index", "catalogue"}.intersection(names):
        raise ValueError("Duplicate or reserved package name")
    tables = [describe_table(s, r) for s in sources for r in s.package.resources]
    temporary = output / "build.db"
    temporary.unlink(missing_ok=True)
    with duckdb.connect(str(temporary)) as db:
        for table in tables:
            create_view(db, table)
        # Fetch the small council tables in full to avoid inconsistent HTTP range responses.
        db.execute("LOAD httpfs; SET force_download = true")
        catalogue = Catalogue(
            resources=tables, relationships=council_relationships(db), recipes=recipes
        )
        for recipe in recipes:
            if len(db.execute(recipe.sql).fetchall()) < recipe.minimum_rows:
                raise ValueError(f"Too few results for {recipe.question}")
        db.execute("CREATE SCHEMA catalogue")
        store_rows(db, "resources", catalogue.resources)
        store_rows(db, "relationships", catalogue.relationships)
        store_rows(db, "recipes", catalogue.recipes)
        db.execute("""CREATE TABLE catalogue.fields (
            resource_id VARCHAR, field_name VARCHAR, field_type VARCHAR, description VARCHAR
        )""")
        db.executemany(
            "INSERT INTO catalogue.fields VALUES (?, ?, ?, ?)",
            [
                [
                    f"{s.repository}/{s.package.name}/{r.name}",
                    f["name"],
                    f["type"],
                    f.get("description"),
                ]
                for s in sources
                for r in s.package.resources
                for f in r.table_schema["fields"]
            ],
        )
    for name, source in zip(names, sources):
        (details / f"{name}.json").write_text(
            source.package.model_dump_json(by_alias=True)
        )
    (details / "index.json").write_text(catalogue.model_dump_json(indent=2))
    temporary.replace(output / "mysoc.db")
