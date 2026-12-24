"""
Curated council identifiers and measured coverage in the published Parquet files.
"""

from __future__ import annotations

import duckdb
from pydantic import BaseModel


class Relationship(BaseModel):
    source_view: str
    source_column: str
    target_view: str
    target_column: str
    cardinality: str
    guidance: str
    source_rows: int
    null_rows: int
    unmatched_rows: int
    distinct_codes: int
    source_version: str | None = None
    target_version: str | None = None
    match_rate: float | None
    row_change: int


CODE = "local-authority-code"
CURRENT = "uk_la_past_current.uk_local_authorities_current"
FUTURE = "uk_la_future.uk_local_authorities_future"


def council_relationships(db: duckdb.DuckDBPyConnection) -> list[Relationship]:
    """
    Check each registry before publishing many-to-one joins. Retain unmatched counts.
    """
    for registry in (CURRENT, FUTURE):
        if not db.execute(
            f'''SELECT count(*) > 0 AND count(*) = count(DISTINCT "{CODE}") FROM {registry}'''
        ).fetchone()[0]:
            raise ValueError(f"Missing or duplicate council code in {registry}")
    joins = []
    for source, guidance in {
        "uk_la_past_current.lookup_gss_to_registry": "Use non-null GSS codes. Historical boundaries can map to the same council.",
        "uk_la_past_current.lookup_lsoa_to_registry": "Check the small-area vintage and council tier before aggregating.",
        "uk_la_past_current.lookup_name_to_registry": "Deduplicate name/code pairs and resolve ambiguous names using dates.",
        "uk_la_future.lookup_name_to_registry": "Includes planned authorities. Check dates and retain ambiguous matches.",
        "local_authority_net_zero_commitments.promises": "One council can have several targets. Check the scope of each commitment.",
        "local_authority_climate_emergency_declarations.declarations": "Use the declaration flag and date. A missing row does not establish a negative.",
        "local_authority_climate_plans_metadata.plans": "A council can have multiple documents. Check type and retrieval date.",
        "uk_index.la_imd": "Check index vintage and methodology before comparing deprivation.",
        "uk_ruc.la_ruc": "Check the small-area vintage used to classify each council.",
        "uk_local_authority_emissions_data.local_authority_emissions": "Select a year. Check boundary coverage and overlapping tiers before summing.",
    }.items():
        target = FUTURE if source.startswith("uk_la_future.") else CURRENT
        joins.append(measure_join(db, source, CODE, target, guidance))
    for metric in ("emissions", "composite", "physical", "imd", "ruc"):
        source = f"{metric}_distance.distance_map"
        for role in ("A", "B"):
            joins.append(
                measure_join(
                    db,
                    source,
                    f"{CODE}_{role}",
                    CURRENT,
                    "A is the reference council. B is the peer ranked within A.",
                )
            )
    return joins


def measure_join(
    db: duckdb.DuckDBPyConnection, source: str, column: str, target: str, guidance: str
) -> Relationship:
    counts = db.execute(f'''
        SELECT count(*), count(*) FILTER (s."{column}" IS NULL),
               count(*) FILTER (s."{column}" IS NOT NULL AND t."{CODE}" IS NULL),
               count(DISTINCT s."{column}")
        FROM {source} s LEFT JOIN {target} t ON s."{column}" = t."{CODE}"
    ''').fetchone()
    return Relationship(
        source_view=source,
        source_column=column,
        target_view=target,
        target_column=CODE,
        cardinality="many-to-one",
        guidance=guidance,
        source_rows=counts[0],
        null_rows=counts[1],
        unmatched_rows=counts[2],
        distinct_codes=counts[3],
        match_rate=(counts[0] - counts[1] - counts[2]) / counts[0]
        if counts[0]
        else None,
        row_change=counts[0]
        - db.execute(f"SELECT count(*) FROM {source}").fetchone()[0],
    )
