#!/bin/bash
# API on localhost only; the dashboard is the public port. If either process exits, the container exits.
cd /home/user/app/backend && uvicorn app.main:app --host 127.0.0.1 --port 8200 &
cd /home/user/app/web && node server.js &
wait -n
exit $?
