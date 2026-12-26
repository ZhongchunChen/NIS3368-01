-- Local CS pilot only. Freeze common directory topics and anonymous school numbers.
-- Review the topic vocabulary before preparing any forms. Do not export raw profiles.
START TRANSACTION READ ONLY;
WITH topics AS (
  SELECT MIN(BINARY evidence_text) AS topic
  FROM faculty_research_evidence
  WHERE snapshot_date='2026-12-25' AND evidence_kind='official_topic'
  GROUP BY evidence_text
  HAVING COUNT(DISTINCT faculty_id)>=5
  ORDER BY COUNT(DISTINCT faculty_id) DESC, topic LIMIT 100
), records AS (
  SELECT f.faculty_id, f.school_key,
         GROUP_CONCAT(DISTINCT t.topic ORDER BY t.topic SEPARATOR ' | ') AS tags
  FROM faculty f JOIN faculty_research_evidence e USING(snapshot_date,faculty_id)
  JOIN topics t ON CONVERT(t.topic USING utf8mb4) COLLATE utf8mb4_0900_ai_ci = e.evidence_text
  WHERE f.snapshot_date='2026-12-25' AND e.evidence_kind='official_topic'
  GROUP BY f.faculty_id, f.school_key
)
SELECT DENSE_RANK() OVER (ORDER BY school_key), CONVERT(tags USING utf8mb4)
FROM records ORDER BY SHA2(CONCAT('cs-pilot-1/',faculty_id),256);
COMMIT;
