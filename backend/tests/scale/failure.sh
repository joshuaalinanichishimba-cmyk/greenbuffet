#!/bin/bash
# Failure injection on the scale stack: steady light load, then the database
# is stopped for 30 seconds and started again. Records what the API answered
# each second (health) and the load's failures, to see that it fails fast with
# a clear answer and recovers by itself.
source /tmp/gbscale/env.sh
cd /home/claude/greenbuffet/backend
PG=/usr/lib/postgresql/16/bin
pkill -f "port 18100"; sleep 2
WORKERS=2 bash /tmp/gbscale/serve.sh > /dev/null
.venv/bin/locust -f tests/scale/locustfile.py --host http://127.0.0.1:18100 --headless -u 10 -r 5 -t 200s \
   --csv /tmp/gbscale/fail --only-summary > /tmp/gbscale/fail-locust.log 2>&1 &
LOC=$!
( for i in $(seq 1 195); do
    printf '%s %s\n' "$(date +%T)" "$(curl -s -m 12 -o /dev/null -w '%{http_code} %{time_total}' http://127.0.0.1:18100/api/v1/health)"
    sleep 1
  done ) > /tmp/gbscale/fail-health.log &
HL=$!
sleep 60
echo "$(date +%T) database stopping" >> /tmp/gbscale/fail-events.log
su postgres -c "$PG/pg_ctl -D /tmp/gbscale/data -m fast stop" >> /tmp/gbscale/fail-events.log 2>&1
sleep 30
echo "$(date +%T) database starting" >> /tmp/gbscale/fail-events.log
su postgres -c "$PG/pg_ctl -D /tmp/gbscale/data -l /tmp/gbscale/pg.log start" >> /tmp/gbscale/fail-events.log 2>&1
echo "$(date +%T) database started" >> /tmp/gbscale/fail-events.log
wait $LOC
wait $HL
echo done
