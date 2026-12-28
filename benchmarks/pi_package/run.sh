#!/usr/bin/env bash
# Runs the Metasoma system benchmark (Table 10 settings) on a Raspberry Pi and
# packs everything into one results-*.tar.gz file to send back.
set -euo pipefail

# Same settings as the x86 reference run reported in Table 10.
readonly RUNS=5 DURATION=10 PEERS=20 RATES=50,100,250,500 D_FEAT=19
readonly IDLE_SECS=60 METER_SECS=60

cd "$(dirname "$0")"
res="results-$(hostname)-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$res"
exec > >(tee -a "$res/console.log") 2>&1

core=$(($(nproc) - 1))
gov_file="/sys/devices/system/cpu/cpu$core/cpufreq/scaling_governor"
old_gov=$(cat "$gov_file" 2>/dev/null || echo NA)
monitor_pid=""

finish() {
  [[ -n $monitor_pid ]] && kill "$monitor_pid" 2>/dev/null || true
  if [[ $old_gov != NA ]]; then
    echo "$old_gov" | sudo -n tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor >/dev/null 2>&1 || true
  fi
  tar -czf "$res.tar.gz" "$res"
  echo
  echo "=== Done. Please send this file back: $PWD/$res.tar.gz ==="
}
trap finish EXIT

phase() {  # phase NAME START|END
  echo "$1,$2,$(date +%s.%N)" >> "$res/phases.csv"
}

monitor() {  # 1 Hz: time, SoC temp (milli-C), core clock (kHz), throttle flags
  echo "time,temp_mC,freq_khz,throttled" > "$res/monitor.csv"
  local pmic=0
  vcgencmd pmic_read_adc >/dev/null 2>&1 && pmic=1  # Raspberry Pi 5 only
  while true; do
    echo "$(date +%s.%N),$(cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null || echo NA),$(cat /sys/devices/system/cpu/cpu$core/cpufreq/scaling_cur_freq 2>/dev/null || echo NA),$( (vcgencmd get_throttled 2>/dev/null || echo =NA) | cut -d= -f2)" >> "$res/monitor.csv"
    if ((pmic)); then
      { date +%s.%N; vcgencmd pmic_read_adc; } >> "$res/pmic.log"
    fi
    sleep 1
  done
}

{
  echo "model: $( (tr -d '\0' < /proc/device-tree/model) 2>/dev/null || echo unknown)"
  echo "uname: $(uname -a)"
  echo "python: $(python3 --version 2>&1)"
  echo "governor_before: $old_gov"
  echo "bench_core: $core"
  cat /etc/os-release
  free -m
  df -h .
  cat /proc/cpuinfo
  vcgencmd version 2>/dev/null || true
  vcgencmd get_config int 2>/dev/null || true
} > "$res/sysinfo.txt" 2>&1
cp COMMIT SHA256SUMS "$res/"
echo "Device: $(head -1 "$res/sysinfo.txt")"

# Kernel and userland can differ (64-bit kernel with 32-bit Raspberry Pi OS),
# so the Python pointer size decides.
bits=$(python3 -c 'import struct; print(struct.calcsize("P") * 8)')
arch=$(uname -m)
py=$(python3 -c 'import sys; print("cp%d%d" % sys.version_info[:2])')
if [[ $bits != 64 || ! -d wheels/$arch-$py ]]; then
  echo "ERROR: no bundled PyTorch for $arch, ${bits}-bit Python, $py."
  echo "PyTorch needs 64-bit Raspberry Pi OS 12 (Bookworm) or 13 (Trixie)."
  echo "A Pi 2 v1.2, 3, 4 or 5 can run it after flashing the 64-bit image."
  echo "A Pi 1, Zero (first model) or Pi 2 v1.1 cannot."
  exit 1
fi

lib="lib/$arch-$py"
if [[ ! -f $lib/.done ]]; then
  echo "Unpacking packages (one time, a few minutes)..."
  rm -rf "$lib"
  mkdir -p "$lib"
  for w in "wheels/$arch-$py"/*.whl; do python3 -m zipfile -e "$w" "$lib"; done
  touch "$lib/.done"
fi
export PYTHONPATH="$PWD/$lib" PYTHONNOUSERSITE=1
python3 -c 'import torch, numpy, cryptography
print("torch", torch.__version__, torch.__file__)
print("numpy", numpy.__version__, "cryptography", cryptography.__version__)
print(torch.__config__.show())' >> "$res/sysinfo.txt"

meter=n
read -r -t 60 -p "Is a USB power meter connected between charger and Pi? [y/N] " meter || true
echo "power_meter: ${meter:-n}" >> "$res/sysinfo.txt"

if echo performance | sudo -n tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor >/dev/null 2>&1; then
  echo "governor_during: performance" >> "$res/sysinfo.txt"
else
  echo "governor_during: $old_gov (could not change it)" >> "$res/sysinfo.txt"
fi

monitor &
monitor_pid=$!

echo "Idle baseline: ${IDLE_SECS} s. Please do not use the Pi until the end."
phase idle start
sleep "$IDLE_SECS"
phase idle end

echo "Main benchmark (about 5 minutes)..."
phase main start
taskset -c "$core" python3 benchmarks/pi_benchmark.py --runs "$RUNS" \
  --duration "$DURATION" --peers "$PEERS" --rates "$RATES" --d-feat "$D_FEAT" \
  --threads 1 --out "$res/rpi_results.json"
phase main end

if [[ ${meter,,} == y* ]]; then
  echo "phase,watts" > "$res/power_meter.csv"
  echo "Power meter: one ${METER_SECS} s phase at idle and at each packet rate."
  echo "Watch the meter during each phase and type the usual watts shown."
  phase meter_idle start
  sleep "$METER_SECS"
  phase meter_idle end
  read -r -p "Watts at idle: " w
  echo "idle,$w" >> "$res/power_meter.csv"
  for rate in ${RATES//,/ }; do
    echo "Rate $rate pkt/s: read the meter after 'TorchScript export' appears."
    phase "meter_$rate" start
    taskset -c "$core" python3 benchmarks/pi_benchmark.py --runs 1 \
      --duration "$METER_SECS" --peers "$PEERS" --rates "$rate" \
      --d-feat "$D_FEAT" --threads 1 --out "$res/meter_$rate/results.json"
    phase "meter_$rate" end
    read -r -p "Watts at $rate pkt/s: " w
    echo "$rate,$w" >> "$res/power_meter.csv"
  done
fi
