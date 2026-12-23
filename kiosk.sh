#!/bin/bash
# Keeps Chromium fullscreen on the slideshow once the local server answers.
URL="http://localhost:8080/?seconds=15&refresh=10"

until curl -s -o /dev/null http://localhost:8080/; do sleep 2; done

BROWSER=$(command -v chromium-browser || command -v chromium) || exit 1

page_hangs() {
  # Only a 503 counts: without an answer the server is the problem, not the browser.
  [ "$(curl -s -m 10 -o /dev/null -w '%{http_code}' http://localhost:8080/api/page-alive)" = 503 ]
}

while true; do
  "$BROWSER" --kiosk --noerrdialogs --disable-infobars --incognito \
    --disable-session-crashed-bubble --check-for-update-interval=31536000 \
    "$URL" &
  PID=$!
  HUNG=
  TICKS=0
  while kill -0 "$PID" 2>/dev/null; do
    sleep 5
    TICKS=$((TICKS + 1))
    # A new browser gets 5 minutes to load the page. A crashed tab leaves the browser itself running.
    if [ "$TICKS" -ge 60 ] && page_hangs; then
      HUNG=1
      echo "Pagina reageert niet meer, browser wordt herstart"
      kill "$PID"
      sleep 5
      kill -9 "$PID" 2>/dev/null
      break
    fi
  done
  # A crash exits non-zero and restarts; closing the browser yourself (Alt+F4) exits 0 and stops here.
  wait "$PID" && [ -z "$HUNG" ] && exit 0
  sleep 5
done
