#!/bin/bash
# arms.sh TRACE OUTDIR ITERATIONS ENDTIME ARM...   (arm = name:dynamics:separate:rampKmh:trucks)
cd ~/scratch/i829; T=$1; D=$2; I=$3; E=$4; shift 4; mkdir -p $D
for a in "$@"; do IFS=: read n d s r t <<< "$a"
 nice ~/tools/jdk-25.0.3+9/bin/java -XX:ActiveProcessorCount=3 -Xmx5g -cp .:run.jar Corridor ${LINKS:-corr_links.tsv} $T $D/$n $D/$n.csv $n $d $s $r $t $I $E corr_links.tsv ${DYN:-queue} > $D/$n.log 2>&1 &
done; wait; grep -hE "error|Exception" $D/*.log | head; cat $D/*.csv
