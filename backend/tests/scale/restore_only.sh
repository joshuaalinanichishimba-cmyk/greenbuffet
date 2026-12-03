#!/bin/bash
# Restores the dump made by backup_restore.sh into a new database and compares
# counts and money totals with the source. Isolated scale cluster only.
PG=/usr/lib/postgresql/16/bin; U="-h 127.0.0.1 -p 55433 -U postgres"; SRC=greenbuffet_test_scale; DST=greenbuffet_test_scale_restored
$PG/psql $U -d postgres -qc "DROP DATABASE IF EXISTS $DST"
$PG/psql $U -d postgres -qc "CREATE DATABASE $DST OWNER gb_app_scale"; $PG/psql $U -d $DST -qc "CREATE EXTENSION IF NOT EXISTS pg_stat_statements"
t2=$(date +%s)
$PG/pg_restore $U -d $DST -j 2 --no-owner --role=gb_app_scale /tmp/gbscale/backup/scale.dump; echo "pg_restore_exit=$?"
t3=$(date +%s); echo "restore_seconds=$((t3-t2))"
t4=$(date +%s); $PG/psql $U -d $DST -qc "ANALYZE"; echo "analyze_seconds=$(( $(date +%s)-t4 ))"
Q="select (select count(*) from orders), (select count(*) from payments), (select count(*) from journal_lines), (select count(*) from stock_moves), (select coalesce(sum(total_ngwee),0) from orders where status='paid'), (select coalesce(sum(amount_ngwee),0) from payments where status<>'failed'), (select sum(debit_ngwee)-sum(credit_ngwee) from journal_lines), (select sum(debit_ngwee) from ledger_day_totals), (select sum(debit_ngwee) from journal_lines jl join journal_entries je on je.id=jl.entry_id where je.status='posted'), (select count(*) from pg_trigger where tgname like 'ledger_%' and not tgisinternal), (select count(*) from pg_indexes where schemaname='public')"
echo "source:   $($PG/psql $U -d $SRC -Atc "$Q")"
echo "restored: $($PG/psql $U -d $DST -Atc "$Q")"
$PG/psql $U -d $DST -Atc "select pg_size_pretty(pg_database_size('$DST'))"
