"""
Check join semantics using local fixtures and verify the generated portal artefacts.
"""

from __future__ import annotations

import json
import unittest
from importlib.resources import files
from pathlib import Path

import duckdb
from ruamel.yaml import YAML

from mysoc_catalogue.catalogue import Catalogue
from mysoc_catalogue.council_joins import (
    CODE,
    CURRENT,
    FUTURE,
    council_relationships,
    measure_join,
)
from mysoc_catalogue.inventory import Recipe


class CouncilTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = duckdb.connect()
        self.addCleanup(self.db.close)
        self.db.execute(f"""
            CREATE SCHEMA uk_la_past_current;
            CREATE TABLE {CURRENT} AS
              SELECT * FROM (VALUES ('SOM', 'Old', NULL, '2023-04-01'),
                                    ('SMT', 'New', '2023-04-01', NULL))
              t("{CODE}", "official-name", "start-date", "end-date");
            CREATE TABLE uk_la_past_current.lookup_name_to_registry AS
              SELECT * FROM (VALUES ('Somerset','SOM'), ('Somerset','SMT'),
                                    ('Somerset','SMT'), ('Unknown',NULL), ('Missing','ZZZ'))
              t("la-name", "{CODE}");
        """)

    def test_name_recipe_keeps_distinct_candidates(self) -> None:
        recipes = YAML(typ="safe").load(
            files("mysoc_catalogue").joinpath("recipes.yaml").read_text()
        )
        recipe = next(
            Recipe.model_validate(r) for r in recipes if "Somerset" in r["question"]
        )
        codes = [row[0] for row in self.db.execute(recipe.sql).fetchall()]
        self.assertCountEqual(codes, ["SOM", "SMT"])

    def test_coverage_counts_unmatched_and_null_rows_separately(self) -> None:
        edge = measure_join(
            self.db, "uk_la_past_current.lookup_name_to_registry", CODE, CURRENT, ""
        )
        self.assertEqual(edge.source_rows, 5)
        self.assertEqual(edge.distinct_codes, 3)
        self.assertEqual(edge.null_rows, 1)
        self.assertEqual(edge.unmatched_rows, 1)

    def test_duplicate_or_null_target_rejected(self) -> None:
        self.db.execute("CREATE SCHEMA uk_la_future")
        self.db.execute(f"CREATE TABLE {FUTURE} AS SELECT * FROM {CURRENT}")
        for code in ("SMT", None):
            with self.subTest(code=code):
                self.db.execute(f'INSERT INTO {FUTURE} ("{CODE}") VALUES (?)', [code])
                with self.assertRaisesRegex(ValueError, "Missing or duplicate"):
                    council_relationships(self.db)
                self.db.execute(f'DELETE FROM {FUTURE} WHERE "official-name" IS NULL')


class PublishedTests(unittest.TestCase):
    def test_identifier_guide(self) -> None:
        guide = json.loads(Path("identifiers.json").read_text())
        index = json.loads(Path("duck/catalogue/index.json").read_text())
        self.assertEqual(index["identifier_guide_url"], guide["url"])
        columns = {r["view_name"]: r["columns"] for r in index["resources"]}
        for scheme in guide["schemes"].values():
            for reference in scheme["references"]:
                self.assertIn(reference["field"], columns[reference["view"]])
        for view, examples in guide["examples"].items():
            for field, annotation in examples.items():
                with self.subTest(view=view, field=field):
                    self.assertIn(field, columns[view])
                    scheme = guide["schemes"][annotation["scheme"]]
                    self.assertIn(annotation["role"], scheme["roles"])
                    self.assertLessEqual(annotation.keys(), guide["properties"].keys())
                    self.assertEqual(
                        bool(annotation.get("separator")),
                        annotation.get("multiple", False),
                    )

    def test_generated_files(self) -> None:
        directory = Path("duck/catalogue")
        index = Catalogue.model_validate_json((directory / "index.json").read_bytes())
        with duckdb.connect("duck/mysoc.db", read_only=True) as db:
            for name in ("resources", "relationships", "recipes"):
                rows = db.execute(f"SELECT * FROM catalogue.{name}").fetchall()
                self.assertEqual(
                    [list(row) for row in rows],
                    [list(r.model_dump().values()) for r in getattr(index, name)],
                )
            views = {
                row[0]
                for row in db.execute(
                    "SELECT schema_name || '.' || view_name FROM duckdb_views() WHERE NOT internal"
                ).fetchall()
            }
            self.assertEqual(
                views, {t.view_name for t in index.resources if t.view_name}
            )
            fields = db.execute("SELECT count(*) FROM catalogue.fields").fetchone()[0]
            self.assertEqual(fields, sum(len(t.columns) for t in index.resources))
        for table in index.resources:
            detail = json.loads((directory / table.details).read_bytes())
            self.assertEqual(detail["version"], table.version)
            resource = next(
                r for r in detail["resources"] if r["name"] == table.id.split("/")[-1]
            )
            self.assertEqual(
                [f["name"] for f in resource["schema"]["fields"]], table.columns
            )
