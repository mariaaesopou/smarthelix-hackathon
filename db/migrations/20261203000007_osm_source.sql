-- migrate:up
-- A live source of SMEs: named businesses in Greece from OpenStreetMap, through the Overpass
-- API (services/pipeline/src/pipeline/connectors/osm.py). Open data under the ODbL, which
-- asks for credit: the source link and this note give it.
INSERT INTO sources (name, base_url, terms_note) VALUES
  ('osm', 'https://www.openstreetmap.org', '© OpenStreetMap contributors, ODbL: businesses in Greece')
ON CONFLICT (name) DO UPDATE
  SET base_url = EXCLUDED.base_url, terms_note = EXCLUDED.terms_note;

-- migrate:down
-- Removes the source only while nothing refers to it.
DELETE FROM sources s
WHERE s.name = 'osm'
  AND NOT EXISTS (SELECT 1 FROM sync_runs r WHERE r.source = s.name)
  AND NOT EXISTS (SELECT 1 FROM source_records r WHERE r.source = s.name);
