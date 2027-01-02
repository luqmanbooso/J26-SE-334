#!/usr/bin/env bash
# Builds events.apk with the Android SDK tools. Usage: build.sh <sdk folder> <output folder>
set -e
app="$(cd "$(dirname "$0")" && pwd)"; sdk="$1"; out="$2"
path() { command -v cygpath >/dev/null && cygpath -m "$1" || echo "$1"; }
tools="$sdk/build-tools/34.0.0"; android="$(path "$sdk/platforms/android-34/android.jar")"
mkdir -p "$out/gen" "$out/classes"
"$tools/aapt2" compile --dir "$(path "$app/res")" -o "$(path "$out/res.zip")"
"$tools/aapt2" link -I "$android" --manifest "$(path "$app/AndroidManifest.xml")" --java "$(path "$out/gen")" -o "$(path "$out/base.apk")" "$(path "$out/res.zip")"
find "$app/src" "$out/gen" -name "*.java" | while read -r f; do path "$f"; done > "$out/sources.txt"
javac -nowarn --release 8 -cp "$android" -d "$(path "$out/classes")" "@$(path "$out/sources.txt")"
find "$out/classes" -name "*.class" | while read -r f; do path "$f"; done > "$out/classes.txt"
java -cp "$(path "$tools/lib/d8.jar")" com.android.tools.r8.D8 --lib "$android" --min-api 24 --output "$(path "$out")" "@$(path "$out/classes.txt")"
(cd "$out" && jar uf base.apk classes.dex)
"$tools/zipalign" -f 4 "$(path "$out/base.apk")" "$(path "$out/aligned.apk")"
[ -f "$out/debug.jks" ] || keytool -genkeypair -keystore "$(path "$out/debug.jks")" -storepass android -keypass android -alias debug -keyalg RSA -validity 9999 -dname CN=demo
java -jar "$(path "$tools/lib/apksigner.jar")" sign --ks "$(path "$out/debug.jks")" --ks-pass pass:android --out "$(path "$out/events.apk")" "$(path "$out/aligned.apk")"
echo "built $out/events.apk"
