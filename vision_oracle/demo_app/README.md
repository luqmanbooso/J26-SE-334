# Demo events app

A small Android app with one **planted** bug, used to show C1, C2, C3 and C4 working together on a phone.

The bug: when the request for an event fails, the details page shows the word "null" for date, venue and price. With a working connection the page is correct.

```bash
bash vision_oracle/demo_app/build.sh /d/Android build/demo_app     # needs build-tools 34.0.0, platform 34 and a JDK
adb install -r build/demo_app/events.apk
```

Run it with `vision_oracle/live_demo.py`. The steps are in the runbook, section 8.
