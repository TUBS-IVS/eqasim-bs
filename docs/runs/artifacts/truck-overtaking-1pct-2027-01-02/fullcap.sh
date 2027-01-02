#!/bin/bash
# One iteration of the 1 % scenario with the road capacity of 100 %: vehicles can follow each other closely, so overtaking becomes visible.
cd ~/scratch/i829/small
for a in old new; do c=i846_1pct_config.xml; [ $a = new ] && c=config_new.xml
 (nice ~/tools/jdk-25.0.3+9/bin/java -Xmx14g -XX:ActiveProcessorCount=8 -Dmatsim.useLocalDtds=true -cp ../new.jar org.eqasim.braunschweig.RunSimulation --config-path $c \
  --config:controler.outputDirectory full_$a --config:controler.lastIteration 0 --config:controler.writeEventsInterval 1 --config:qsim.flowCapacityFactor 1.0 --config:qsim.storageCapacityFactor 1.0 \
  --config:global.numberOfThreads 8 --config:qsim.numberOfThreads 4 --config:controler.compressionType gzip > full_$a.log 2>&1
  gzip -cd full_$a/output_events.xml.gz | ~/tools/jdk-25.0.3+9/bin/java -Xmx4g -cp .. Gap ../small_links.tsv passes_$a.txt > full_$a.gap
  gzip -cd full_$a/output_events.xml.gz | python3 ../pass_lanes.py passes_$a.txt passes_by_lane_$a.csv) &
done; wait; for a in old new; do echo "== $a"; tail -1 full_$a.log | cut -c1-120; head -5 full_$a.gap; done
