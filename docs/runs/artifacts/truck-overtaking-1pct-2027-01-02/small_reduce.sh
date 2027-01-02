#!/bin/bash
# Reduce the final events of both small runs with the reader of the cause analysis.
cd ~/scratch/i829
for a in old new; do (gzip -cd small/out_$a/output_events.xml.gz | ~/tools/jdk-25.0.3+9/bin/java -Xmx4g Reduce small_links.tsv small/$a > small/$a.reduce.log 2>&1) & done; wait; cat small/old.reduce.log small/new.reduce.log
