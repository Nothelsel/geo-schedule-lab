#!/usr/bin/env bash
# Reproduces every number of results/RESULTS.md.
#   usage: results/run_all.sh            (from a clone, at the recorded SHA)
# Needs: cargo, python3 (stdlib only). Raw per-seed files (about 400 MB) go to $P3_RAW (default results/raw, git-ignored); never commit them.
# Set TMPDIR / CARGO_TARGET_DIR to a roomy disk if /tmp is small.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$PWD
RES=$ROOT/results
RAW=${P3_RAW:-$RES/raw}
mkdir -p "$RAW" "$RES/csv"
export TMPDIR=${TMPDIR:-/tmp}
cargo build --release --locked -p geosched 2>&1 | tail -1
G=${CARGO_TARGET_DIR:-$ROOT/target}/release/geosched
SNAP=$ROOT/snapshots/epoch-1101
WT=$RES/walltimes.csv
echo "step,wall_ms" > "$WT"

timed() { # name cmd...
  local n=$1; shift
  local t0 t1
  t0=$(date +%s%N)
  "$@" > /dev/null   # stdout only; stderr and exit status stay visible (set -e)
  t1=$(date +%s%N)
  echo "$n,$(( (t1 - t0) / 1000000 ))" >> "$WT"
}

{
  echo "date_utc: $(date -u +%FT%TZ)"
  echo "git_head: $(git rev-parse HEAD)"
  echo "uname: $(uname -srm)"
  echo "cpu: $(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2 | xargs) x$(nproc)"
  echo "rustc: $(rustc --version)"
  echo "geosched_sha256: $(sha256sum "$G" | cut -c1-16)"
  (cd "$SNAP" && sha256sum ip.json metro.json jitter50.json groups.json)
} > "$RES/env.txt"

# ---- 1. C4 calibration (pre-registered): ip, ADV 5% Sydney, floor 1/10, R base,1,2,3, 200 seeds
python3 -I "$RES/au_nz.py" "$SNAP/ip.json" > "$RES/c4_au_nz.txt"
D=5000   # km: any D < 6298 km removes exactly the AU+NZ validators, of which there are none (nearest: Singapore, 6298 km)
timed c4 "$G" sweep --snapshot "$SNAP/ip.json" --out "$RAW/c4.csv" --run-length base,1,2,3 --stake-floor 1/10 \
  --seeds 200 --group-by validator --inject ADV:5:-33.87,151.21 --drop-within-km $D \
  --hist ADV --hist-grouping validator --hist-out "$RES/csv/c4_hist.csv"
# C4b (post hoc sensitivity, NOT the pre-registered test): also drop all validators within D km of Sydney
for D2 in 9000 11000; do
  timed c4b_$D2 "$G" sweep --snapshot "$SNAP/ip.json" --out "$RAW/c4b_$D2.csv" --run-length 1,2,3 --stake-floor 1/10 \
    --seeds 200 --group-by validator --inject ADV:5:-33.87,151.21 --drop-within-km $D2 \
    --hist ADV --hist-grouping validator --hist-out "$RES/csv/c4b_hist_D$D2.csv"
done
# stake/floor sensitivity of the ADV run-length distribution
for cfg in "3 1/10" "5 1/20" "5 3/20" "8 1/10" "10 1/10"; do
  set -- $cfg
  tag=s$1_f$(echo "$2" | tr / _)
  timed c4s_$tag "$G" sweep --snapshot "$SNAP/ip.json" --out "$RAW/c4s_$tag.csv" --run-length 1,2,3 --stake-floor "$2" \
    --seeds 200 --group-by validator --inject ADV:$1:-33.87,151.21 --drop-within-km $D \
    --hist ADV --hist-grouping validator --hist-out "$RES/csv/c4s_hist_$tag.csv"
done

# ---- 2. main grid: 3 modes x R x 3 floors x 20 seeds
for mode in ip metro jitter50; do
  extra=()
  [ "$mode" = ip ] && extra=(--include-real)
  timed main_$mode "$G" sweep --snapshot "$SNAP/$mode.json" --out "$RAW/main_$mode.csv" \
    --per-seed-out "$RAW/main_${mode}_perseed.csv" --global-out "$RES/csv/main_${mode}_global.csv" \
    --run-length base,1,3,5,7 --stake-floor 1/20,1/10,3/20 --seeds 20 \
    --group-by validator,operator,hosting,family,country "${extra[@]}"
done

# ---- 3. adversary grid: stake x metro x R, floor 1/10, 20 seeds, ip
ADV_TMP=$(mktemp -d "${TMPDIR:-/tmp}/adv.XXXXXX"); trap 'rm -rf "$ADV_TMP"' EXIT   # per-run scratch, no race on a shared P3_RAW
: > "$RAW/adv_summary.csv"; : > "$RAW/adv_perseed.csv"
first=1
while IFS=, read -r code name lat lon _src; do
  [ "$code" = code ] && continue
  for st in 1 3 5; do
    nm=${code}_$st
    "$G" sweep --snapshot "$SNAP/ip.json" --out "$ADV_TMP/a.csv" --per-seed-out "$ADV_TMP/a_ps.csv" \
      --run-length base,3,7 --stake-floor 1/10 --seeds 20 --group-by validator --inject "$nm:$st:$lat,$lon" > /dev/null   # stdout only
    if [ $first = 1 ]; then head -1 "$ADV_TMP/a.csv" > "$RAW/adv_summary.csv"; head -1 "$ADV_TMP/a_ps.csv" > "$RAW/adv_perseed.csv"; first=0; fi
    # a bare grep would exit 1 on no match and silently stop the script under set -e: fail loudly instead
    grep ',inject:' "$ADV_TMP/a.csv" >> "$RAW/adv_summary.csv" || { echo "ERROR: no inject row in a.csv for $nm" >&2; exit 1; }
    grep ',inject:' "$ADV_TMP/a_ps.csv" >> "$RAW/adv_perseed.csv" || { echo "ERROR: no inject row in a_ps.csv for $nm" >&2; exit 1; }
  done
done < "$ROOT/tools/metros.csv"
cp "$RAW/adv_summary.csv" "$RES/csv/adv_summary.csv"
cp "$RAW/adv_perseed.csv" "$RAW/adv_perseed_keep.csv"


# ---- 3b. post hoc: Sydney 5% with all validators within 9000 km removed (the SIMD-like scenario), R base,3,7
timed syd5_drop9000 "$G" sweep --snapshot "$SNAP/ip.json" --out "$RAW/syd5_drop9000.csv" --per-seed-out "$RAW/syd5_drop9000_ps.csv" \
  --run-length base,3,7 --stake-floor 1/10 --seeds 20 --group-by validator --inject SYD_5:5:-33.8678,151.2073 --drop-within-km 9000

# ---- 4. sybil test: A:10 once vs A:5 twice, Frankfurt and Sydney, R 3,7, 50 seeds, groupings validator+operator
FRA="50.1155,8.6842"; SYD="-33.8678,151.2073"
for city in FRA SYD; do
  eval "ll=\$$city"
  timed sybil_${city}_1x10 "$G" sweep --snapshot "$SNAP/ip.json" --out "$RAW/sybil_${city}_1x10.csv" --per-seed-out "$RAW/sybil_${city}_1x10_ps.csv" --schedule-out "$RAW/sybil_${city}_1x10_sched.csv" \
    --run-length base,3,7 --stake-floor 1/10 --seeds 50 --group-by validator,operator --inject "A:10:$ll"
  timed sybil_${city}_2x5 "$G" sweep --snapshot "$SNAP/ip.json" --out "$RAW/sybil_${city}_2x5.csv" --per-seed-out "$RAW/sybil_${city}_2x5_ps.csv" --schedule-out "$RAW/sybil_${city}_2x5_sched.csv" \
    --run-length base,3,7 --stake-floor 1/10 --seeds 50 --group-by validator,operator --inject "A:5:$ll" --inject "A:5:$ll"
done

# ---- analysis (CIs, amplification, verdict, tables)
python3 -I "$RES/adv_radius.py" "$SNAP/ip.json" > "$RES/adv_radius.txt"
python3 -I "$RES/location_mass.py" "$SNAP" > "$RES/location_mass.txt"
python3 -I "$RES/analyze.py" "$SNAP" "$RAW" "$RES" > /dev/null   # stdout only; its log is analysis_log.txt
python3 -I "$RES/render_tables.py" "$RES"
# IPDB2 (second IP database, internal) vs this run: needs the unpublished baseline CSVs in $IPDB2_BASELINE;
# without them the script prints a message and exits 0, and the committed sensitivity_table.md is kept
python3 -I "$RES/sensitivity_table.py" "$RES" > "$RES/sensitivity_table.md.tmp"
if [ -s "$RES/sensitivity_table.md.tmp" ]; then mv "$RES/sensitivity_table.md.tmp" "$RES/sensitivity_table.md"; else rm -f "$RES/sensitivity_table.md.tmp"; fi
echo done
