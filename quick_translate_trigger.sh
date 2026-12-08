#!/usr/bin/env bash
# SIGUSR1 to the service's main process, found by unit rather than by matching
# a command line (--kill-whom=main keeps it off anything else in the cgroup).
# A service that isn't up is started first, so the hotkey or the app's icon
# works after "Stop service" too. The unit is Type=notify and app.py reports
# ready only once the SIGUSR1 handler is in, so `systemctl start` returns
# when the signal can no longer kill the process — and a start already in
# progress (login, a double press) is waited on rather than signalled early,
# which is why "activating" counts as not up.
UNIT=quicktranslate.service
if ! systemctl --user -q is-active "$UNIT"; then
    systemctl --user start "$UNIT" || exit 1
fi
exec systemctl --user kill --kill-whom=main -s SIGUSR1 "$UNIT"
