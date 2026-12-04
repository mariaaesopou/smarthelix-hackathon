-- migrate:up
-- A live source of SMEs and young businesses: active companies from ΓΕΜΗ, the Greek business
-- registry (services/pipeline/src/pipeline/connectors/gemi.py). Open data read with a personal
-- API key (GEMI_API_KEY in .env); the source link and this note credit it.
INSERT INTO sources (name, base_url, terms_note) VALUES
  ('gemi', 'https://opendata.businessportal.gr', 'ΓΕΜΗ open data (Κεντρική Υπηρεσία ΓΕΜΗ): active companies in Greece')
ON CONFLICT (name) DO UPDATE
  SET base_url = EXCLUDED.base_url, terms_note = EXCLUDED.terms_note;

-- migrate:down
-- Removes the source only while nothing refers to it.
DELETE FROM sources s
WHERE s.name = 'gemi'
  AND NOT EXISTS (SELECT 1 FROM sync_runs r WHERE r.source = s.name)
  AND NOT EXISTS (SELECT 1 FROM source_records r WHERE r.source = s.name);
