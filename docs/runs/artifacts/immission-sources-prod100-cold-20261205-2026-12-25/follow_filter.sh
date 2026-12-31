#!/bin/bash
# Filter an emission-events file while the tool still writes it (#760): keeps the lines of the pattern file.
# usage: follow_filter.sh <events file> <pid of the writing java> <pattern file> <target .xml.gz>
# <target>.OK appears only when the gzip stream was complete and the closing tag was seen.
set -o pipefail
export LC_ALL=C
echo 1000 > /proc/self/oom_score_adj
rm -f "$4.OK"
tail --pid="$2" -c +1 -f "$1" | gzip -dc | grep -aF -f "$3" | gzip -1 > "$4"
status=("${PIPESTATUS[@]}")
if [ "${status[1]}" = 0 ] && [ "${status[2]}" = 0 ] && [ "${status[3]}" = 0 ] && gzip -dc "$4" | tail -1 | grep -q "</events>"; then
  echo "$(date -Is) complete" > "$4.OK"
else
  echo "$(date -Is) FAILED ${status[*]}" > "$4.FAILED"
fi
