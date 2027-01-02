# Demo events app

A small Android app with two **planted** bugs, used to show C1, C2, C3 and C4 working together on a phone.

1. When the request for an event fails, the details page shows the word "null" for date, venue and price.
2. Refresh waits for the server on the main thread, so a slow network freezes the app. The app logs the length of each freeze (`adb logcat -s HeartDemo`).

With a working connection both pages are correct.

```bash
bash vision_oracle/demo_app/build.sh /d/Android build/demo_app     # needs build-tools 34.0.0, platform 34 and a JDK
adb install -r build/demo_app/events.apk
```

Run it with `vision_oracle/live_demo.py` (`--fault loss` for the first bug, `--fault latency` for the second). The steps are in the runbook, section 8.
