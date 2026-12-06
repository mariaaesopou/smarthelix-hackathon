#!/bin/bash
# Runs inside the postgres container: `make seed` and `pnpm db:seed`.
# Loads each synthetic seed file unless it is already there. Running them again on a loaded
# database is not harmless: 002 would add the 40 planted cross-source duplicate pairs (80
# profiles) back as separate, unmerged profiles with no ML results.
# "Already there" is checked per file, so a database with only live data, or one where an earlier
# load stopped half way (say after 002), gets the files it is missing:
#   001: the hand-made dev profile b0000000-...-000000000001 exists
#   002: seed source records exist (their ids look like a-seed-184)
#   003: the hand-made partners run d0000000-...-0000000000aa exists
set -e
q() { psql -At -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"; }
has_001=$(q "SELECT count(*) FROM profiles WHERE id = 'b0000000-0000-4000-8000-000000000001'")
has_002=$(q "SELECT count(*) FROM source_records WHERE source_id LIKE '%-seed-%'")
has_003=$(q "SELECT count(*) FROM ml_runs WHERE id = 'd0000000-0000-4000-8000-0000000000aa'")
loaded=0
for f in 001_dev:$has_001 002_profiles:$has_002 003_dev_partners:$has_003; do
  name=${f%%:*}; present=${f##*:}
  if [ "$present" -gt 0 ]; then
    echo "seed $name: already there, skipped"
  else
    echo "seed $name: loading"
    bash /dbtests/run.sh "/seeds/$name.sql"
    loaded=1
  fi
done
if [ "$loaded" = 0 ]; then
  echo "seed skipped: the seeds are already loaded."
  echo "To start again from an empty database run: make reset CONFIRM=yes   (this deletes ALL data)"
else
  echo "seed loaded"
fi
