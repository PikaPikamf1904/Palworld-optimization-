#!/usr/bin/env bash
# Live check of the Linux capture path: palkit steamos -> MangoHud -> palkit import/compare.
#
# Runs vkcube under Xvfb with software Vulkan (lavapipe) and the real MangoHud layer.
# This is evidence for Linux + MangoHud only. It says nothing about a Steam Machine,
# Proton or Palworld.
#
# Usage:  tests/live/linux_capture.sh
# Exit:   0 every check passed, 1 at least one check failed, 77 skipped (a tool is missing).
# Needs:  python3, Xvfb, xdotool, vkcube, mangohud, lavapipe (lvp_icd.json). taskset is used if present.
# Works only inside a new temporary folder, which is removed on exit. The repository is not changed.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
KIT=$(cd "$HERE/../.." && pwd)
RUNS=${RUNS:-2}            # runs per arm
LOG_SECONDS=${LOG_SECONDS:-4}
AUTOSTART=1
PASSED=0
FAILED=0
PIDS=""

say_pass() { PASSED=$((PASSED + 1)); echo "PASS: $1${2:+ - $2}"; }
say_fail() { FAILED=$((FAILED + 1)); echo "FAIL: $1${2:+ - $2}"; }

# ---- tools ---------------------------------------------------------------
missing=""
for tool in python3 Xvfb xdotool vkcube mangohud timeout; do
    command -v "$tool" >/dev/null 2>&1 || missing="$missing $tool"
done
LVP=$(ls /usr/share/vulkan/icd.d/lvp_icd*.json 2>/dev/null | head -1)
[ -n "$LVP" ] || missing="$missing lavapipe"
if [ -n "$missing" ]; then
    echo "SKIPPED: these tools are missing:$missing"
    echo "Nothing was tested. This is not a pass."
    exit 77
fi
CPUS=""
command -v taskset >/dev/null 2>&1 && CPUS="taskset -c 0,1"

WORK=$(mktemp -d "${TMPDIR:-/tmp}/palkit-linux-capture.XXXXXX") || exit 1

cleanup() {
    for pid in $PIDS; do kill "$pid" 2>/dev/null; done
    # Only the vkcube processes this script started (matched by their unique --c count).
    for count in $VK_COUNTS; do pkill -f -- "vkcube --c $count " 2>/dev/null; done
    pkill -f -- "$WORK/bin/" 2>/dev/null   # the session stand-in, only from this run
    sleep 0.5
    rm -rf "$WORK"
}
VK_COUNTS=""
trap cleanup EXIT

# ---- X display -------------------------------------------------------------
n=99
while [ -e "/tmp/.X11-unix/X$n" ] && [ "$n" -lt 150 ]; do n=$((n + 1)); done
DISPLAY_NAME=":$n"
Xvfb "$DISPLAY_NAME" -screen 0 1280x1024x24 -nolisten tcp >"$WORK/xvfb.log" 2>&1 &
PIDS="$PIDS $!"
export DISPLAY="$DISPLAY_NAME"
export VK_ICD_FILENAMES="$LVP"
ready=0
for _ in $(seq 1 40); do
    if xdotool getdisplaygeometry >/dev/null 2>&1; then ready=1; break; fi
    sleep 0.25
done
if [ "$ready" -ne 1 ]; then
    say_fail "X server" "Xvfb on $DISPLAY_NAME did not start; see $WORK/xvfb.log"
    echo "Passed $PASSED, failed $FAILED"
    exit 1
fi

# ---- helpers ---------------------------------------------------------------
make_kit() {
    mkdir -p "$1" && cp -r "$KIT/palkit" "$KIT/palkit.sh" "$KIT/palkit.cmd" "$KIT/config" "$1/"
}

kit_run() {  # kit_run FOLDER ARGS... : run palkit from a copy of the kit
    local folder=$1
    shift
    (cd "$folder" && ./palkit.sh "$@")
}

launch_line() {  # launch_line FOLDER ARGS... : the line palkit steamos prints
    kit_run "$@" | grep 'MANGOHUD_CONFIGFILE=' | head -1
}

# Runs vkcube with the printed launch line, bounded by SECONDS. Returns 0 or 124 (timeout).
run_vkcube() {  # run_vkcube FOLDER LINE WIDTH HEIGHT COUNT SECONDS
    local folder=$1 line=$2 width=$3 height=$4 count=$5 bound=$6
    local cmd=${line//%command%/$CPUS vkcube --c $count --width $width --height $height --present_mode 2}
    (cd "$folder" && timeout "$bound" bash -c "$cmd") >>"$WORK/vkcube.log" 2>&1
    local status=$?
    if [ "$status" -ne 0 ] && [ "$status" -ne 124 ]; then
        echo "  vkcube ended with status $status (see $WORK/vkcube.log)"
    fi
    return 0
}

refused() {  # refused STATUS OUTPUT: palkit said no. A usage error is a harness bug, not a refusal.
    [ "$1" -ne 0 ] && ! echo "$2" | grep -q -e "Saved" -e "usage:"
}

log_count() {  # number of MangoHud logs in a folder, summaries not counted
    ls "$1"/*.csv 2>/dev/null | grep -vc '_summary\.csv$' || true
}

newest_log() {
    ls -t "$1"/*.csv 2>/dev/null | grep -v '_summary\.csv$' | head -1
}

span_seconds() {  # seconds covered by a MangoHud log (last elapsed value, in nanoseconds)
    tail -1 "$1" | awk -F, '{ printf "%.2f", $NF / 1000000000 }'
}

# ---- 1. the launch line ----------------------------------------------------
K1="$WORK/kit"
make_kit "$K1"
LINE=$(launch_line "$K1" steamos --autostart $AUTOSTART --seconds $LOG_SECONDS)
if [ -z "$LINE" ]; then
    say_fail "launch line" "palkit steamos printed no MANGOHUD_CONFIGFILE line"
else
    ok=1
    case "$LINE" in *"mangohud %command%") ;; *) ok=0 ;; esac
    grep -q "^autostart_log=$AUTOSTART\$" "$K1/mangohud.conf" || ok=0
    grep -q "^log_duration=$LOG_SECONDS\$" "$K1/mangohud.conf" || ok=0
    grep -q "^toggle_logging=Shift_L+F2\$" "$K1/mangohud.conf" || ok=0
    if [ "$ok" -eq 1 ]; then say_pass "launch line" "palkit steamos writes autostart, duration and the toggle"; else say_fail "launch line" "config does not match the printed options"; fi
fi

# ---- 2. two arms, real logs, import and compare ---------------------------
SCENARIO=linux-capture-test
arm_ok=1
for round in $(seq 1 "$RUNS"); do
    for arm in small large; do
        case $arm in small) w=640; h=480 ;; large) w=1280; h=720 ;; esac
        before=$(log_count "$K1/mangohud-logs")
        count=$((100000 + round * 10 + ${#arm}))
        VK_COUNTS="$VK_COUNTS $count"
        run_vkcube "$K1" "$LINE" "$w" "$h" "$count" $((AUTOSTART + LOG_SECONDS + 3))
        after=$(log_count "$K1/mangohud-logs")
        if [ "$after" -ne $((before + 1)) ]; then
            arm_ok=0
            say_fail "one log per run ($arm round $round)" "expected one new log, found $((after - before))"
            continue
        fi
        sleep 4   # MangoHud keeps writing for a few seconds; record refuses a log that is still growing
        out=$(kit_run "$K1" record "$SCENARIO" "$arm" --seconds $LOG_SECONDS 2>&1)
        case "$out" in *Saved*) ;; *) arm_ok=0; say_fail "record ($arm round $round)" "$out" ;; esac
    done
done
if [ "$arm_ok" -eq 1 ]; then say_pass "two arms recorded" "$RUNS runs each, $(basename "$K1")/results"; fi

RESULTS="$K1/results/$SCENARIO"
for arm in small large; do
    n=$(ls -d "$RESULTS/$arm"/*/ 2>/dev/null | wc -l)
    [ "$n" -eq "$RUNS" ] && say_pass "saved runs ($arm)" "$n" || say_fail "saved runs ($arm)" "found $n, expected $RUNS"
done
if kit_run "$K1" compare "$SCENARIO" --baseline small > "$WORK/compare.txt" 2>&1 && [ -f "$RESULTS/report.md" ] && [ -f "$RESULTS/report.json" ]; then
    if grep -q "small" "$RESULTS/report.md" && grep -q "large" "$RESULTS/report.md"; then
        say_pass "compare" "report.md and report.json name both arms"
    else
        say_fail "compare" "report.md does not name both arms"
    fi
else
    say_fail "compare" "palkit compare did not write the report"
fi
sed -n '/^## Baseline/,$p' "$RESULTS/report.md" | sed 's/^/    report: /'

# ---- 3. Left Shift + F2 toggle, sent with xdotool -----------------------------
K3="$WORK/kit-toggle"
make_kit "$K3"
kit_run "$K3" steamos --seconds 120 >/dev/null
LINE3=$(launch_line "$K3" steamos --seconds 120)
COUNT3=990001
VK_COUNTS="$VK_COUNTS $COUNT3"
cmd3=${LINE3//%command%/$CPUS vkcube --c $COUNT3 --width 640 --height 480 --present_mode 2}
(cd "$K3" && timeout 60 bash -c "$cmd3") >>"$WORK/vkcube.log" 2>&1 &
PIDS="$PIDS $!"
sleep 3
tap() {  # one short tap: the overlay polls keys per frame, so an instant press can be missed
    xdotool keydown Shift_L keydown F2 2>/dev/null
    sleep 0.15
    xdotool keyup F2 keyup Shift_L 2>/dev/null
}
if pgrep -f -- "vkcube --c $COUNT3 " >/dev/null; then
    tap; sleep 3; tap; sleep 2
    after=$(log_count "$K3/mangohud-logs")
    if [ "$after" -eq 1 ]; then
        span=$(span_seconds "$(newest_log "$K3/mangohud-logs")")
        if awk -v s="$span" 'BEGIN { exit !(s >= 2.0 && s <= 4.5) }'; then
            say_pass "Left Shift + F2 toggle (xdotool tap)" "one log, $span s between taps"
        else
            say_fail "Left Shift + F2 toggle" "one log, but it covers $span s; expected about 3 s"
        fi
    else
        say_fail "Left Shift + F2 toggle" "found $after logs after two taps, expected 1"
    fi
else
    say_fail "Left Shift + F2 toggle" "vkcube did not stay running"
fi
for count in $COUNT3; do pkill -f -- "vkcube --c $count " 2>/dev/null; done

# ---- 4. no log produced ------------------------------------------------------
K4="$WORK/kit-none"
make_kit "$K4"
LINE4=$(launch_line "$K4" steamos --autostart 600 --seconds 4)
COUNT4=980001
VK_COUNTS="$VK_COUNTS $COUNT4"
run_vkcube "$K4" "$LINE4" 320 240 "$COUNT4" 3
if [ "$(log_count "$K4/mangohud-logs")" -eq 0 ]; then
    out4=$(kit_run "$K4" record "$SCENARIO" none 2>&1); status4=$?
    if [ "$status4" -ne 0 ] && echo "$out4" | grep -q "no MangoHud log found"; then
        say_pass "no log produced" "palkit record refuses with a clear message"
    else
        say_fail "no log produced" "record exit $status4: $out4"
    fi
else
    say_fail "no log produced" "a log was written before the autostart time"
fi

# ---- 5. _summary files are never imported ------------------------------------
if [ -n "$(ls "$K1/mangohud-logs"/*_summary.csv 2>/dev/null)" ]; then
    picked=$(newest_log "$K1/mangohud-logs")
    case "$picked" in *_summary.csv) say_fail "summary file ignored" "picked $picked" ;; *) ;; esac
    mkdir -p "$WORK/only-summary"
    : > "$WORK/only-summary/x_summary.csv"
    only=$(python3 -I - "$K1" "$WORK/only-summary" <<'PY'
import sys, pathlib
sys.path.insert(0, sys.argv[1])
from palkit import recorder
recorder.MANGOHUD_LOGS = pathlib.Path(sys.argv[2])
print("none" if recorder.newest_mangohud_log() is None else "picked")
PY
)
    if [ "$only" = "none" ] && [ "$picked" != "" ]; then say_pass "summary file ignored" "a folder with only a _summary file gives no log"; else say_fail "summary file ignored" "only-summary folder gave: $only"; fi
else
    say_fail "summary file ignored" "no _summary.csv was written in the earlier runs"
fi

# ---- 6. a folder path with spaces --------------------------------------------
K6="$WORK/with spaces/kit copy"
make_kit "$K6"
LINE6=$(launch_line "$K6" steamos --autostart $AUTOSTART --seconds $LOG_SECONDS)
COUNT6=970001
VK_COUNTS="$VK_COUNTS $COUNT6"
run_vkcube "$K6" "$LINE6" 640 480 "$COUNT6" $((AUTOSTART + LOG_SECONDS + 3))
if [ "$(log_count "$K6/mangohud-logs")" -eq 1 ]; then
    csv6=$(newest_log "$K6/mangohud-logs")
    out6=$(kit_run "$K6" import "$csv6" spaces-test small 2>&1)
    case "$out6" in Saved*) say_pass "path with spaces" "log written and imported from a folder with spaces" ;; *) say_fail "path with spaces" "$out6" ;; esac
else
    say_fail "path with spaces" "no log in a folder with spaces"
fi

# ---- 7. HOME like SteamOS (/home/deck) -------------------------------------
HOMEDECK="$WORK/home/deck"
mkdir -p "$HOMEDECK"
COUNT7=960001
VK_COUNTS="$VK_COUNTS $COUNT7"
info7=$(HOME="$HOMEDECK" kit_run "$K1" info 2>&1); status7=$?
if [ "$status7" -eq 0 ]; then
    HOME="$HOMEDECK" run_vkcube "$K1" "$LINE" 640 480 "$COUNT7" $((AUTOSTART + LOG_SECONDS + 3))
    sleep 4
    out7=$(HOME="$HOMEDECK" kit_run "$K1" record "$SCENARIO" deckhome --seconds $LOG_SECONDS 2>&1); status7b=$?
    leftover=$(find "$HOMEDECK" \( -name results -o -name mangohud-logs -o -name mangohud.conf -o -name Engine.ini \) | head -3)
    if [ "$status7b" -eq 0 ] && [ -z "$leftover" ] && ! echo "$out7" | grep -q "usage:"; then
        say_pass "HOME=/home/deck-style path" "info, steamos and record work; nothing written under HOME"
    else
        say_fail "HOME=/home/deck-style path" "record exit $status7b: $out7; written under HOME: $leftover"
    fi
else
    say_fail "HOME=/home/deck-style path" "palkit info failed: $info7"
fi

# ---- 8. record with no new log: a stale log must not be saved ---------------
K8="$WORK/kit-stale"
make_kit "$K8"
mkdir -p "$K8/mangohud-logs"
stale="$K8/mangohud-logs/vkcube_2020-01-01_00-00-00.csv"
newest_in_k1=$(newest_log "$K1/mangohud-logs")
if [ -n "$newest_in_k1" ]; then
    awk -F, 'BEGIN { OFS = "," } NR <= 2 { print; next } { $1 = $1 + 1; print }' "$newest_in_k1" > "$stale"
    touch -d '2020-01-01 00:00:00' "$stale"
    out8=$(kit_run "$K8" record "$SCENARIO" stale --seconds $LOG_SECONDS 2>&1); status8=$?
    if refused "$status8" "$out8"; then
        say_pass "stale log not saved" "record refused: $out8"
    else
        say_fail "stale log not saved" "record saved a log from 2020 with no new run ($out8)"
    fi
else
    say_fail "stale log not saved" "no log from earlier runs to copy"
fi

# ---- 9. record saves a short log although --seconds asks for more ----------
K9="$WORK/kit-short"
make_kit "$K9"
COUNT9=950001
VK_COUNTS="$VK_COUNTS $COUNT9"
LINE9=$(launch_line "$K9" steamos --autostart $AUTOSTART --seconds $LOG_SECONDS)
run_vkcube "$K9" "$LINE9" 640 480 "$COUNT9" $((AUTOSTART + LOG_SECONDS + 3))
out9=$(kit_run "$K9" record "$SCENARIO" short --seconds 60 2>&1); status9=$?
if refused "$status9" "$out9"; then
    say_pass "short log refused" "$out9"
else
    say_fail "short log refused" "record --seconds 60 saved a $LOG_SECONDS s log without a warning"
fi

# ---- 10. a log still being written ------------------------------------------
K10="$WORK/kit-live"
make_kit "$K10"
COUNT10=940001
VK_COUNTS="$VK_COUNTS $COUNT10"
LINE10=$(launch_line "$K10" steamos --autostart 1 --seconds 30)
cmd10=${LINE10//%command%/$CPUS vkcube --c $COUNT10 --width 640 --height 480 --present_mode 2}
(cd "$K10" && timeout 40 bash -c "$cmd10") >>"$WORK/vkcube.log" 2>&1 &
PIDS="$PIDS $!"
sleep 6
out10=$(kit_run "$K10" record "$SCENARIO" live --seconds 30 2>&1); status10=$?
for count in $COUNT10; do pkill -f -- "vkcube --c $count " 2>/dev/null; done
if refused "$status10" "$out10"; then
    say_pass "log still being written" "record refused: $out10"
else
    say_fail "log still being written" "record saved a log that was still being written: $out10"
fi

# ---- 11. palkit session completes on Linux, with vkcube standing in for the game ----
# session finds the game by its Windows process name and starts it through Steam.
# A symlink with that name points at vkcube, and the launch hook starts it. Only this script does that.
K11="$WORK/kit-session"
make_kit "$K11"
mkdir -p "$WORK/bin"
ln -sf "$(command -v vkcube)" "$WORK/bin/Palworld-Win64-Shipping.exe"
: > "$WORK/Engine.ini"
cat > "$WORK/session-driver.py" <<'PY'
import os, subprocess, sys
kit, ini, scenario, seconds, vk = sys.argv[1:6]
stand_in = os.environ["STAND_IN"]  # from the environment: pgrep -f reads argv, so the name must not be in it
sys.path.insert(0, kit)
import palkit.__main__ as cli
from palkit import recorder, system
AUTOSTART = 8  # the stand-in logs from 8 s after launch, so the lap has started first
original = recorder.write_mangohud_config
def with_autostart(*args, **named):
    original(*args, **named)  # exactly as palkit calls it, so a wrong call shows up here
    return original(args[0], AUTOSTART)
recorder.write_mangohud_config = with_autostart
def launch_stand_in():
    command = original(int(seconds), AUTOSTART).replace("%command%", f"{stand_in} {vk}")
    subprocess.Popen(["timeout", "30", "bash", "-c", command], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True
system.launch_game = launch_stand_in
code = cli.main(["session", scenario, "--arms", "vanilla", "--runs", "1", "--laps", "1", "--seconds", seconds,
                 "--no-check", "--no-backup", "--ini", ini])
print("SESSION_EXIT", code)
PY
(cd "$K11" && STAND_IN="$WORK/bin/Palworld-Win64-Shipping.exe" timeout 170 python3 -I "$WORK/session-driver.py" \
    "$K11" "$WORK/Engine.ini" session-test 4 "--c 1000000 --width 640 --height 480 --present_mode 2" \
    > "$WORK/session.txt" 2>&1)
runs11=$(find "$K11/results/session-test" -name meta.json 2>/dev/null | wc -l)
if grep -q "^SESSION_EXIT 0" "$WORK/session.txt" && [ -f "$K11/results/session-test/report.md" ] \
   && [ "$runs11" -eq 2 ] && grep -q '"done": 2' "$K11/results/session-test/session.json" \
   && ! grep -q "not saved" "$WORK/session.txt"; then
    say_pass "palkit session on Linux" "2 launches (1 warm-up, 1 counted), 2 runs saved, report written"
else
    say_fail "palkit session on Linux" "exit line: $(grep SESSION_EXIT "$WORK/session.txt"); saved runs: $runs11; last lines: $(tail -2 "$WORK/session.txt" | tr '\n' ' ')"
fi

echo "Passed $PASSED, failed $FAILED"
[ "$FAILED" -eq 0 ]
