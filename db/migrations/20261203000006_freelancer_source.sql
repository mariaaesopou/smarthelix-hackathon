-- migrate:up
-- The first live source: public profiles of freelancers in Greece from the Freelancer.com
-- API (services/pipeline/src/pipeline/connectors/freelancer.py). base_url opens in a browser,
-- like the other sources; the connector itself calls the API at FREELANCER_API_URL.
INSERT INTO sources (name, base_url, terms_note) VALUES
  ('freelancer', 'https://www.freelancer.com', 'Freelancer.com public profiles (Greece), used with written permission')
ON CONFLICT (name) DO UPDATE
  SET base_url = EXCLUDED.base_url, terms_note = EXCLUDED.terms_note;

-- migrate:down
-- Removes the source only while nothing refers to it.
DELETE FROM sources s
WHERE s.name = 'freelancer'
  AND NOT EXISTS (SELECT 1 FROM sync_runs r WHERE r.source = s.name)
  AND NOT EXISTS (SELECT 1 FROM source_records r WHERE r.source = s.name);
