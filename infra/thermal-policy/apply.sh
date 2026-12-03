#!/bin/sh
# Conservative CPU cooling. No reboot, storage, voltage or fan changes.
set -eu
case "$(hostname)" in jupiter|saturno|urano) ;; *) exit 2;; esac
for p in /sys/devices/system/cpu/cpufreq/policy*; do
  [ ! -f "$p/scaling_governor" ] || printf 'powersave\n' > "$p/scaling_governor"
  [ ! -f "$p/energy_performance_preference" ] || printf 'power\n' > "$p/energy_performance_preference"
done
printf '1\n' > /sys/devices/system/cpu/intel_pstate/no_turbo
# Retain Urano's existing maximum performance cap.
if [ "$(hostname)" = urano ]; then
  printf '80\n' > /sys/devices/system/cpu/intel_pstate/max_perf_pct
fi
