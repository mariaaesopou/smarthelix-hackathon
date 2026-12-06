#!/bin/bash
# Runs inside the postgres container: `make seed` and `pnpm db:seed`.
# Loads the synthetic seeds unless they are already there. Running them again on a loaded
# database is not harmless: it adds the 40 planted cross-source duplicate pairs (80 profiles)
# back as separate, unmerged profiles with no ML results.
# "Already there" means seed source records exist (their ids look like a-seed-184). A database
# with only live data, or one where an earlier load stopped half way, still gets the seeds.
set -e
n=$(psql -At -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT count(*) FROM source_records WHERE source_id LIKE '%-seed-%'")
if [ "$n" -gt 0 ]; then
  echo "seed skipped: the seeds are already loaded ($n seed records)."
  echo "To start again from an empty database run: make reset CONFIRM=yes   (this deletes ALL data)"
  exit 0
fi
for f in 001_dev 002_profiles 003_dev_partners; do
  bash /dbtests/run.sh "/seeds/$f.sql"
done
echo "seed loaded"
