#!/usr/bin/env bash
# FEC ZIP loose_colocator + street canonicalize. Does not run --step address.
set -uo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
TS=$(date +%Y%m%d_%H%M%S)
LOG="${CANON_LOG:-$ROOT/logs/overnight_address_canonicalize_${TS}.log}"
STATUS="$ROOT/overnight_address_canonicalize_status.txt"
PIDFILE="$ROOT/overnight_address_canonicalize.pid"
DB="${DB:-/Volumes/Data/final/irs990.duckdb}"
FINAL="${FINAL:-/Volumes/Data/final}"
export DUCKDB_MEMORY_LIMIT="${DUCKDB_MEMORY_LIMIT:-12GB}"
export DUCKDB_TEMP_DIRECTORY="${DUCKDB_TEMP_DIRECTORY:-/Volumes/Insurrection/990data/duckdb_tmp}"
export DUCKDB_THREADS="${DUCKDB_THREADS:-1}"

mkdir -p "$ROOT/logs" "$DUCKDB_TEMP_DIRECTORY" 2>/dev/null || true
echo $$ >"$PIDFILE"
{
  echo "started_at=$(date '+%Y-%m-%d %H:%M:%S')"
  echo "pid=$$"
  echo "log=$LOG"
  echo "status=running"
  echo "db=$DB"
  echo "duckdb_memory=$DUCKDB_MEMORY_LIMIT"
} >"$STATUS"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG"; }
log "=== address canonicalize START pid=$$ memory=$DUCKDB_MEMORY_LIMIT ==="
df -h /Volumes/Data /Volumes/Insurrection | tee -a "$LOG"

set +e
caffeinate -i -s python3 -u address_canonicalize_processor.py --db-path "$DB" >>"$LOG" 2>&1
rc=$?
set -e

if [[ $rc -eq 0 ]]; then
  log "address canonicalize completed successfully"
  {
    echo "finished_at=$(date '+%Y-%m-%d %H:%M:%S')"
    echo "pid=$$"
    echo "log=$LOG"
    echo "status=success"
    echo "exit_code=0"
  } >"$STATUS"
else
  log "address canonicalize failed rc=$rc"
  {
    echo "finished_at=$(date '+%Y-%m-%d %H:%M:%S')"
    echo "pid=$$"
    echo "log=$LOG"
    echo "status=failed"
    echo "exit_code=$rc"
  } >"$STATUS"
fi
echo "done rc=$rc $(date '+%Y-%m-%d %H:%M:%S')" >>"$PIDFILE"
exit "$rc"
