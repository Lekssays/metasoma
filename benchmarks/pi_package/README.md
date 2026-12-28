# Metasoma Raspberry Pi benchmark

This package measures how fast the Metasoma detector runs on a Raspberry Pi.
It needs no internet and installs nothing on the system. Everything stays in
this folder.

## What you need

- A Raspberry Pi 2 v1.2, 3, 4 or 5 running 64-bit Raspberry Pi OS 12
  (Bookworm) or 13 (Trixie). To check, run `uname -m` and
  `getconf LONG_BIT`. They should print `aarch64` and `64`.
- About 2 GB of free space on the SD card.
- The official power supply, and no other heavy programs running.
- Optional: a USB power meter between the charger and the Pi.

## Run it

```bash
tar xzf metasoma-pi-bench-aarch64.tar.gz
cd metasoma-pi-bench
./run.sh
```

The script asks one question: whether a power meter is connected. Then leave
the Pi alone. The run takes about 10 minutes, or about 15 with a power meter.
If `sudo` works without a password, the script fixes the CPU at full speed
during the run and restores the old setting at the end.

When it finishes, it prints the name of a file like
`results-raspberrypi-20270104-153000.tar.gz`. Please send that file back.
Send it even if the script printed an error, because the file then explains
what went wrong.

## What it records

The benchmark runs on random inputs and a model with random weights. It reads
no network traffic and sends nothing anywhere. The results file holds the
timings, CPU and memory use, the Pi model, the OS version, CPU temperature
and clock speed, and the power meter readings you typed.
