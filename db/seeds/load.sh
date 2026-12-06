#!/bin/bash
# Runs inside the postgres container: `make seed`.
# Loads the synthetic seeds ONLY into an empty database. Re-running them on a loaded one is not
# harmless: it adds the 40 planted cross-source duplicate pairs (80 profiles) back as separate,
# unmerged profiles with no ML results.
set -e
n=$(psql -At -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT count(*) FROM profiles")
if [ "$n" -gt 0 ]; then
  echo "seed skipped: the database already holds $n profiles (the seeds are for an empty database)"
  exit 0
fi
for f in 001_dev 002_profiles 003_dev_partners; do
  bash /dbtests/run.sh "/seeds/$f.sql"
done
echo "seed loaded"
