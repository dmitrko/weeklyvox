-- Упоминания персон в новостях GDELT GKG за 90 дней (по числу статей).
-- Persons: имена через ';'. Один человек в статье считается один раз (DISTINCT).
WITH base AS (
  SELECT DATE(_PARTITIONTIME) AS d, LOWER(TRIM(p)) AS name, DocumentIdentifier AS doc
  FROM `gdelt-bq.gdeltv2.gkg_partitioned`, UNNEST(SPLIT(Persons, ';')) AS p
  WHERE _PARTITIONTIME >= TIMESTAMP(DATE_SUB(CURRENT_DATE(), INTERVAL 92 DAY))
    AND _PARTITIONTIME <  TIMESTAMP(DATE_SUB(CURRENT_DATE(), INTERVAL 2 DAY))
    AND Persons IS NOT NULL AND p LIKE '% %'
), daily AS (
  SELECT name, d, COUNT(DISTINCT doc) AS n FROM base GROUP BY name, d
), tot AS (
  SELECT name, SUM(n) AS n90 FROM daily GROUP BY name ORDER BY n90 DESC LIMIT 8000
)
SELECT daily.name, daily.d, daily.n FROM daily JOIN tot USING (name)
