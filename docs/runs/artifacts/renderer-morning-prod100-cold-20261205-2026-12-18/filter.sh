#!/bin/bash
# Stream-cut the archive events to 05:45-09:35 and keep only the event types the renderer uses.
SRC=~/prod100_cold_20261205/eqasim-bs/eqasim-data/output_bs_100pct_allfeat_popsim/matsim_output/output_events.xml.gz
T0=${T0:-20700}; T1=${T1:-34500}
zcat "$SRC" | mawk -F"\"" -v t0=$T0 -v t1=$T1 '
NR<=2 {print; next}
/<event / { t=$2+0; if (t>t1) {exit}; if (t>=t0 && ($4=="entered link" || $4=="left link" || $4=="vehicle leaves traffic")) print }
END {print "</events>"}' | gzip -1 > data/events_0545_0935.xml.gz
