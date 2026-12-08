#!/bin/sh
# Start-up for the staging copy on Render's free plan. Never used at the
# restaurant, and never for real sales.
# 1. Adds any new tables and columns (removes nothing, makes no owner).
# 2. Makes the first owner from BOOTSTRAP_OWNER_EMAIL and _PASSWORD, only
#    while the system has no owner at all; it does nothing after that.
# 3. Loads the menu if it is empty.
# 4. Starts the server, then tops up the made-up trade in the background.
set -e
python -m app.migrate
# Owner locked out and no command line here: OWNER_RECOVERY_PASSWORD in the
# hosting settings (see app/recover_owner.py). Does nothing when it is not set.
python -m app.recover_owner || true
# The shared test password is never filled in on a hosted copy, and staging
# refuses to start while that switch is on: make sure it is off (harmless
# when it already is; it changes no password).
python -m app.test_sign_in --off > /dev/null || true
# The shared test password is in the code: no made-up account keeps it here.
python -m app.rotate_shared_password || true
# Made-up demo accounts get the password shown on the sign-in page, when
# DEMO_PUBLIC_PASSWORD is set (never a real person's account).
python -m app.demo_public || true
python -m app.retire_authenticator || true
python -m app.bootstrap_owner || true
python -m app.seed_menu || true
( sleep 40; python -m app.demo_data > /tmp/demo-data.log 2>&1 || tail -n 20 /tmp/demo-data.log ) &
exec python -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-10000}" --workers 1 --proxy-headers --forwarded-allow-ips "*"