-- With the three CSVs in the working directory, run duckdb < council-peers.sql
WITH peers AS (
    SELECT "local-authority-code_B" AS code, position
    FROM read_csv_auto('distance_map.csv')
    WHERE "local-authority-code_A" = 'BIR' AND position <= 3
), selected AS (
    SELECT 'BIR' AS code, 0 AS position
    UNION ALL
    SELECT code, position FROM peers
)
SELECT s.position, s.code, c."nice-name", e."Year", e."Total Emissions:kt CO2"
FROM selected AS s
LEFT JOIN read_csv_auto('uk_local_authorities_current.csv') AS c
    ON c."local-authority-code" = s.code
LEFT JOIN read_csv_auto('local_authority_emissions.csv') AS e
    ON e."local-authority-code" = s.code AND e."Year" = 2020
ORDER BY s.position, s.code;
