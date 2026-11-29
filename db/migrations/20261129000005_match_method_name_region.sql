-- migrate:up
-- Cross-source deduplication (day 7): two profiles from different sources with the same
-- normalised name and region are merged, and the records moved over are marked 'name_region'.
ALTER TABLE profile_sources DROP CONSTRAINT profile_sources_match_method_check;
ALTER TABLE profile_sources ADD CONSTRAINT profile_sources_match_method_check
  CHECK (match_method IN ('new', 'name_domain', 'name_region', 'manual'));

-- migrate:down
UPDATE profile_sources SET match_method = 'manual' WHERE match_method = 'name_region';
ALTER TABLE profile_sources DROP CONSTRAINT profile_sources_match_method_check;
ALTER TABLE profile_sources ADD CONSTRAINT profile_sources_match_method_check
  CHECK (match_method IN ('new', 'name_domain', 'manual'));
