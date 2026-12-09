#!/bin/sh
# Start-up for the staging copy on Render's free plan. Never used at the
# restaurant, and never for real sales.
#
# Since 1.41.0 everything runs in one Python process (app/boot.py): the
# server listens at once and answers "starting" while it brings the
# database up to date, checks the accounts (owner recovery, test passwords,
# demo accounts, first owner) and loads the menu if empty; then it serves
# normally and writes a sign-in report to the log. Before, eight separate
# commands ran first and the server took about two minutes to answer after
# Render woke it.
set -e
exec python -m app.boot
