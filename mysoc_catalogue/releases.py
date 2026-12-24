"""
Read the published release manifest and retain the descriptor exactly as supplied.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import urlopen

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
    resources: list[Resource]
    custom: dict[str, Any] = {}
    model_config = ConfigDict(extra="allow")


class Asset(BaseModel):
    url: str


class Release(BaseModel):
    full_version: str
    files: dict[str, Asset]


class Source(BaseModel):
    repository: str
    base_url: str
    package: Package
    release: Release
    raw: bytes

    @property
    def page(self) -> str:
        return f"{self.base_url}/datasets/{self.package.name}/latest"

    @property
    def descriptor(self) -> str:
        return f"{self.base_url}/data/{self.package.name}/latest/datapackage.json"

    @property
    def slug(self) -> str:
        return f"{self.repository}_{self.package.name}"

    def pinned(self, filename: str) -> str:
        return self.release.files[filename].url


def fetch_repository(base: str, repository: str) -> list[Source]:
    with urlopen(f"{base}/data.json", timeout=60) as response:
        manifest = json.load(response)
    if not manifest:
        raise ValueError(f"No packages at {base}")
    sources = []
    for name, record in manifest.items():
        version = record["latest_version"]
        if not re.fullmatch(r"[\w.-]+", name) or not re.fullmatch(
            r"\d+\.\d+\.\d+", version
        ):
            raise ValueError(f"Invalid package or release {name} {version}")
        release = Release.model_validate(record["versions"][version])
        if release.full_version != version:
            raise ValueError(f"Manifest version mismatch for {name}")
        for filename, asset in release.files.items():
            url = urlparse(asset.url)
            if (
                url.scheme != "https"
                or url.netloc not in {urlparse(base).netloc, "mysociety.github.io"}
                or url.path != f"/{repository}/data/{name}/{version}/{filename}"
                or ".." in Path(filename).parts
            ):
                raise ValueError(f"Unexpected release URL {asset.url}")
        url = release.files["datapackage.json"].url
        print(f"Reading {url}", flush=True)
        with urlopen(url, timeout=60) as response:
            raw = response.read()
        package = Package.model_validate_json(raw)
        if package.name != name or package.version != version:
            raise ValueError(f"Descriptor mismatch at {url}")
        sources.append(
            Source(
                repository=repository,
                base_url=base,
                package=package,
                release=release,
                raw=raw,
            )
        )
    return sources
