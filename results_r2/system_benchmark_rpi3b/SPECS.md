# Metasoma benchmark on Raspberry Pi 3 Model B: test platform and reproduction

Run ID: `results-metasoma-pi-20261228-143538` (28 December 2026). Benchmark commit: `7cc59da`. The `COMMIT` file records `48dba47`, the same code before the repository history was rewritten with new commit messages.

Values were read from the device or from the run's own logs. Items marked † come from the board's published specification. Items that nobody recorded are listed under "Not recorded".

## Hardware

| Item | Value |
|---|---|
| Board | Raspberry Pi 3 Model B Rev 1.2, revision code `a02082` |
| SoC | Broadcom BCM2837 |
| CPU | 4 × Arm Cortex-A53 r0p4 (Armv8-A, 64-bit), 1 thread per core |
| CPU clock | 600 MHz minimum, 1200 MHz maximum, no overclock |
| CPU features | `fp asimd evtstrm crc32 cpuid` (no Arm crypto extensions) |
| L1 cache | 32 KiB data (4-way) + 32 KiB instruction (2-way) per core |
| L2 cache | 512 KiB shared, 16-way, 64-byte lines |
| RAM | 1 GB LPDDR2†, configured at 450 MHz; 926,700 kB (905 MiB) visible to Linux |
| Firmware memory split | 948 MB Arm, 76 MB GPU |
| GPU | Broadcom VideoCore IV† (not used by the benchmark) |
| Storage | SanDisk 32 GB microSD, card name `SL32G`, made 06/2017 (manufacturer ID `0x03`, OEM ID `0x5344`) |
| Storage bus | SD High Speed, 50 MHz, 4-bit |
| Ethernet | 10/100 Mbit/s, SMSC LAN9514 over USB 2.0 |
| USB devices when inspected | Logitech Nano receiver, HP KU-0316 keyboard |

## Operating system and firmware

| Item | Value |
|---|---|
| OS | Raspberry Pi OS Lite 64-bit, based on Debian 13.8 (trixie), no desktop |
| Image | `2026-12-24-raspios-trixie-arm64-lite.img.xz` |
| Image SHA-256 | `32c714792587ada27dc9fb56fce9fe6f5232705d2321635ee6866078427e8e34` |
| Image build | pi-gen `ac7da68984dee90bee0e581a3dd2af067ec824bd`, stage2 |
| Kernel | `6.18.65+rpt-rpi-v8`, package `1:6.18.65-1+rpt1`, `SMP PREEMPT`, 250 Hz |
| Architecture | `aarch64` kernel, 64-bit `arm64` userland |
| GPU firmware | 14 September 2026, `a86983925695a7e63166327d7c002d64040ed31d` |
| Firmware package | `raspi-firmware 1:1.20260915-1` |
| C library | glibc 2.41 (`2.41-12+rpt2+deb13u6`) |
| System OpenSSL | 3.5.10 |
| Root filesystem | ext4, mounted `rw,noatime`; I/O scheduler `mq-deadline` |
| Swap | 904 MB zram, zstd |
| Boot target | `multi-user.target` |
| Package changes since the image | None found in the apt history |

All 635 installed packages and their versions are in [installed-packages.tsv](installed-packages.tsv).

Active lines in `/boot/firmware/config.txt` (the image defaults):

```ini
dtparam=audio=on
camera_auto_detect=1
display_auto_detect=1
auto_initramfs=1
dtoverlay=vc4-kms-v3d
max_framebuffers=2
disable_fw_kms_setup=1
arm_64bit=1
disable_overscan=1
arm_boost=1
[cm4]
otg_mode=1
[cm5]
dtoverlay=dwc2,dr_mode=host
[pi5]
dtoverlay=nospi10
[all]
```

Services running when inspected: avahi-daemon, bluetooth, cron, dbus, getty, NetworkManager, ssh, systemd (journald, logind, timesyncd, udevd), wpa_supplicant.

## Python environment

CPython 3.13.5, built with GCC 14.2.0. The packages are the wheels bundled with the benchmark, unpacked into its own folder. Nothing was installed with pip.

| Package | Version |
|---|---|
| torch | 2.11.0+cpu (commit `70d99e998b4955e0049d13a98d77ae1b14db1f45`, OpenBLAS, oneDNN 3.10.2, OpenMP 4.5) |
| numpy | 2.4.6 |
| cryptography | 51.0.1 |
| cffi | 2.1.1 |
| filelock | 4.7.0 |
| fsspec | 2026.9.0 |
| jinja2 | 3.1.6 |
| markupsafe | 3.0.4 |
| mpmath | 1.3.0 |
| networkx | 3.7 |
| pycparser | 3.12 |
| setuptools | 81.0.0 |
| sympy | 1.14.0 |
| typing_extensions | 4.16.0 |

SHA-256 sums of these wheels and the benchmark code are in [benchmark-sha256sums.txt](benchmark-sha256sums.txt).

## Benchmark settings

| Item | Value |
|---|---|
| CPU use | Process pinned to core 3 (`taskset -c 3`), 1 PyTorch thread |
| CPU governor | `performance` during the run (`ondemand` otherwise) |
| Idle period before the run | 60 s |
| Target packet rates | 50, 100, 250, 500 packets/s |
| Trials | 5 per rate, 10 s each, seeds 42 to 46 |
| Overlay peers | 20 |
| Feature / memory size | 19 / 32 |
| Gossip | Every 5 s, first at 0.5 s; 8 memories per round, up to 4 provenance entries each |
| Detector model | 22,806 parameters, random weights (updater 16,320; merger 6,336; packet classifier 84; device classifier 66) |
| Forgery model | MAF, 4 layers, 2 blocks, hidden size 64, 41,728 parameters, random weights |
| Micro-latency samples | 2,000 for updater and classifiers; 500 for merger, MAF and Ed25519; after 100 warm-up iterations |
| Main phase length | 237 s |

`run.sh` runs this command:

```bash
taskset -c 3 python3 benchmarks/pi_benchmark.py --runs 5 --duration 10 \
  --peers 20 --rates 50,100,250,500 --d-feat 19 --threads 1 --out <results>/rpi_results.json
```

## Conditions during the run

Logged once per second, 289 samples covering the idle and main phases.

| Item | Value |
|---|---|
| CPU clock | 1200 MHz in every sample |
| Throttling / undervoltage flags | `0x0` in every sample |
| SoC temperature | 48.3 °C minimum, 53.9 °C mean, 58.0 °C maximum |

## Results to compare against

Mean ± standard deviation over 5 trials (population standard deviation, `ddof=0`).

| Target (packets/s) | Achieved (packets/s) | CPU, % of one core | Memory (MB) | p95 latency (ms) | p99 latency (ms) |
|---|---|---|---|---|---|
| 50 | 49.42 ± 0.00 | 28.66 ± 0.17 | 269.6 ± 0.1 | 5.65 ± 0.06 | 8.22 ± 0.04 |
| 100 | 98.82 ± 0.01 | 56.54 ± 0.11 | 269.6 ± 0.0 | 5.65 ± 0.01 | 8.30 ± 0.07 |
| 250 | 179.57 ± 0.07 | 98.84 ± 0.05 | 269.6 ± 0.0 | 5.53 ± 0.01 | 8.12 ± 0.02 |
| 500 | 179.57 ± 0.12 | 98.80 ± 0.06 | 269.6 ± 0.0 | 5.54 ± 0.01 | 8.08 ± 0.03 |

The core is saturated at the 250 and 500 targets, so about 180 packets/s is the maximum for this setup.

| Operation | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) |
|---|---|---|---|---|
| Updater, per packet | 3.266 | 3.226 | 3.357 | 5.046 |
| Classifiers, per packet | 1.444 | 1.404 | 1.540 | 2.316 |
| Updater + classifiers | 4.710 | 4.639 | 4.834 | 7.347 |
| Merger, batch of 8 | 1.716 | 1.677 | 1.791 | 2.595 |
| MAF forgery check, batch of 8 | 13.401 | 13.242 | 13.528 | 19.328 |
| Ed25519, 2 verifications | 0.962 | 0.955 | 0.989 | 1.060 |

## How to reproduce

1. Write the image above to a microSD card and check its SHA-256 first.
2. On first boot, create a user with passwordless `sudo`. Without it, `run.sh` can't set the `performance` governor.
3. Don't upgrade packages. Compare versions with `installed-packages.tsv`.
4. Build the `metasoma-pi-bench` bundle with `benchmarks/pi_package/build.sh` (commit `7cc59da` or tag `v2.0-tops-r2`) and copy it to the Pi. It includes the wheels and needs about 2 GB free.
5. Check the bundle, then run it and leave the Pi idle otherwise:

```bash
cd metasoma-pi-bench
sha256sum -c SHA256SUMS
./run.sh
```

6. Answer `N` to the power meter question to match this run.
7. In the results, check that `monitor.csv` shows `1200000` kHz and `0x0` throughout.

## Limits to report

- **Power was not measured.** The `est_*_power_w` and `est_incremental_mj_per_pkt` fields in `rpi_results.json` are estimates that assume a Raspberry Pi 2B (1.10 W idle, 0.225 W per active core). They are not valid measurements for this Pi 3B.
- **Model weights are not seeded.** The script creates the models before it sets any seed, so weights differ on every run. Timings should be close but not identical, and model outputs won't match.
- **Inputs are synthetic.** Packets are random vectors and gossip goes over local loopback, so real capture and network costs are not included.
- **The packet replay excludes signature checks.** Ed25519 is timed only as a separate operation.

## Not recorded

Fill these in before publishing, if known:

- Power supply model and rating
- Case, heatsink or fan
- Room temperature
- What was connected during the run (network cable, display, USB devices)
