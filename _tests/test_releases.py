"""
Exercise manifest selection, optional metadata and the portal's trust boundary.
"""

from __future__ import annotations

import json
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import duckdb

from mysoc_catalogue.inventory import (
    Recipe,
    describe_fields,
    describe_table,
    foreign_keys,
    published_recipes,
)
from mysoc_catalogue.releases import Source, fetch_repository


class ReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = "https://example.org/sample"
        self.manifest = {
            "test": {
                "latest_version": "1.2.0",
                "versions": {
                    "1.2.0": {
                        "full_version": "1.2.0",
                        "files": {
                            name: {"url": f"{self.base}/data/test/1.2.0/{name}"}
                            for name in ["datapackage.json", "codes.csv"]
                        },
                    }
                },
            }
        }
        self.package = {
            "name": "test",
            "version": "1.2.0",
            "title": "Code lookup",
            "description": "Example",
            "resources": [
                {
                    "name": "codes",
                    "path": "codes.csv",
                    "format": "csv",
                    "title": "Codes",
                    "schema": {
                        "fields": [
                            {
                                "name": "code",
                                "type": "string",
                                "custom": {"concept": "other:code", "units": "units"},
                            }
                        ],
                        "foreignKeys": [
                            {
                                "fields": "code",
                                "reference": {"resource": "", "fields": "code"},
                            }
                        ],
                    },
                }
            ],
        }

    def load(self) -> Source:
        files = [
            BytesIO(json.dumps(obj).encode()) for obj in [self.manifest, self.package]
        ]
        with patch("mysoc_catalogue.releases.urlopen", side_effect=files):
            return fetch_repository(self.base, "sample")[0]

    def test_version_mismatch(self) -> None:
        self.package["version"] = "2.0.0"
        with self.assertRaisesRegex(ValueError, "Descriptor mismatch"):
            self.load()
        self.manifest["test"]["versions"]["1.2.0"]["full_version"] = "2.0.0"
        with self.assertRaisesRegex(ValueError, "Manifest version mismatch"):
            self.load()

    def test_optional_metadata_and_self_reference(self) -> None:
        source = self.load()
        resource = source.package.resources[0]
        table = describe_table(source, resource)
        self.assertIsNone(table.pinned_parquet_url)
        self.assertIsNone(table.view_name)
        self.assertEqual(table.use_for, [])
        self.assertEqual(json.loads(source.raw), self.package)
        self.assertEqual(foreign_keys(table, resource)[0].target_resource_id, table.id)
        field = describe_fields(table, resource, {})[0]
        self.assertEqual(field.concept, "other:code")
        self.assertEqual(field.units, "units")
        self.assertIsNone(field.concept_url)
        self.assertIsNone(field.scheme)

    def test_publisher_examples_cannot_claim_review(self) -> None:
        self.package["custom"] = {
            "recipes": [
                {
                    "question": "Example",
                    "sql": "Untrusted text",
                    "origin": "portal",
                    "id": "example",
                    "version": "0",
                },
                {"question": "Other", "sql": "Legacy example"},
                {"question": "Reviewed", "sql": "Duplicate"},
            ]
        }
        recipes = published_recipes(
            [self.load()], [Recipe(question="Reviewed", sql="SELECT 1")]
        )
        self.assertEqual(len(recipes), 3)
        self.assertEqual(recipes[1].origin, "publisher")
        self.assertEqual(recipes[1].id, "test/example")
        self.assertEqual(recipes[1].version, "1.2.0")
        self.assertIsNone(recipes[2].caveat)


class InventoryTests(unittest.TestCase):
    def test_registry_inventory(self) -> None:
        fields = json.loads(Path("duck/catalogue/fields.json").read_bytes())
        with duckdb.connect("duck/mysoc.db", read_only=True) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM catalogue.fields").fetchone()[0],
                len(fields),
            )
            councils = db.execute("""
                SELECT role FROM catalogue.fields WHERE concept='mysoc:local-authority-code'
                AND view_name LIKE 'uk_la_%' AND field_name='local-authority-code'
            """).fetchall()
            self.assertCountEqual(
                [r[0] for r in councils], ["primary"] * 2 + ["subject"] * 4
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM catalogue.fields WHERE scheme='mysoc:gss-lad-unknown' AND concept='mysoc:local-authority-code'"
                ).fetchone()[0],
                0,
            )
            self.assertGreater(
                db.execute(
                    "SELECT count(*) FROM catalogue.fields WHERE scheme='mysoc:local-authority' AND role='successor'"
                ).fetchone()[0],
                0,
            )
            self.assertGreater(
                db.execute(
                    "SELECT count(*) FROM catalogue.foreign_keys WHERE resource_id=target_resource_id"
                ).fetchone()[0],
                0,
            )
            self.assertGreaterEqual(
                db.execute("""
                SELECT count(DISTINCT r.id) FROM catalogue.fields f JOIN catalogue.recipes r
                ON list_contains(r.views,f.view_name) AND r.version=f.version
                WHERE r.origin='publisher' AND r.dialect='duckdb' AND f.concept='mysoc:local-authority-code'
            """).fetchone()[0],
                5,
            )
