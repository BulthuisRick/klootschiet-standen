#!/bin/bash
# Starts Chromium fullscreen on the slideshow once the local server answers.
URL="http://localhost:8080/?seconds=15&refresh=10"

until curl -s -o /dev/null http://localhost:8080/; do sleep 2; done

BROWSER=$(command -v chromium-browser || command -v chromium) || exit 1
# A crash exits non-zero and restarts; closing the browser yourself (Alt+F4) exits 0 and stops here.
until "$BROWSER" --kiosk --noerrdialogs --disable-infobars --incognito \
  --disable-session-crashed-bubble --check-for-update-interval=31536000 \
  "$URL"; do
  sleep 5
done
