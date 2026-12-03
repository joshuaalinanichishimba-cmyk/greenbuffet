#!/bin/bash
# Times a full logical backup of the 1,000,000-order scale database and a
# restore into a new database, then compares counts and money totals.
# Isolated scale cluster only (port 55433, greenbuffet_test_* names).
set -uo pipefail  # pg_restore exits 1 for the harmless extension comment
PG=/usr/lib/postgresql/16/bin
SRC=greenbuffet_test_scale
DST=greenbuffet_test_scale_restored
U="-h 127.0.0.1 -p 55433 -U postgres"
OUT=/tmp/gbscale/backup
mkdir -p $OUT
rm -f $OUT/scale.dump

t0=$(date +%s)
$PG/pg_dump $U -Fc -Z 6 -f $OUT/scale.dump $SRC
t1=$(date +%s)
echo "dump_seconds=$((t1-t0)) dump_mb=$(( $(stat -c %s $OUT/scale.dump) / 1048576 ))"
sha256sum $OUT/scale.dump | cut -c1-16 | sed 's/^/sha256=/'

$PG/psql $U -d postgres -qc "DROP DATABASE IF EXISTS $DST"
$PG/psql $U -d postgres -qc "CREATE DATABASE $DST OWNER gb_app_scale"; $PG/psql $U -d $DST -qc "CREATE EXTENSION IF NOT EXISTS pg_stat_statements"
t2=$(date +%s)
$PG/pg_restore $U -d $DST -j 2 --no-owner --role=gb_app_scale $OUT/scale.dump
t3=$(date +%s)
echo "restore_seconds=$((t3-t2))"

Q="select (select count(*) from orders), (select count(*) from payments), (select count(*) from journal_lines),
 (select count(*) from stock_moves), (select coalesce(sum(total_ngwee),0) from orders where status='paid'),
 (select coalesce(sum(amount_ngwee),0) from payments where status<>'failed'),
 (select sum(debit_ngwee)-sum(credit_ngwee) from journal_lines),
 (select sum(debit_ngwee) from ledger_day_totals), (select sum(debit_ngwee) from journal_lines jl join journal_entries je on je.id=jl.entry_id where je.status='posted'),
 (select count(*) from pg_trigger where tgname like 'ledger_%' and not tgisinternal)"
a=$($PG/psql $U -d $SRC -Atc "$Q")
b=$($PG/psql $U -d $DST -Atc "$Q")
echo "source:   $a"
echo "restored: $b"
[ "$a" = "$b" ] && echo "MATCH" || echo "DIFFERENT"
