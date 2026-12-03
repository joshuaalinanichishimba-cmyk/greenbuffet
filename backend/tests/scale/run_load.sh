#!/bin/bash
# Staged load test on the isolated scale stack: LEVELS, DUR (seconds), TAG, with
# resource sampling (monitor.py) alongside. Results in /tmp/gbscale.
source /tmp/gbscale/env.sh
cd /home/claude/greenbuffet/backend
DUR=${DUR:-120}
for U in ${LEVELS:-10 25 50 100 200}; do
  .venv/bin/python tests/scale/monitor.py /tmp/gbscale/res-$TAG-$U.csv $((DUR+5)) &
  MON=$!
  .venv/bin/locust -f tests/scale/locustfile.py --host http://127.0.0.1:18100 --headless -u $U -r $(( U<20 ? U : 20 )) \
     -t ${DUR}s --csv /tmp/gbscale/load-$TAG-$U --only-summary > /tmp/gbscale/locust-$TAG-$U.log 2>&1
  wait $MON
  echo "level $U done"
done
