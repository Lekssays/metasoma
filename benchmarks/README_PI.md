# Metasoma Embedded System Benchmark Guide (Raspberry Pi 2 Model B)

This benchmark suite (`benchmarks/pi_benchmark.py`) reproduces all system-level metrics requested in the ACM TOPS revision (traffic replay rate, peer count, measurement duration, per-stage inference latency, communication overhead, CPU/RAM footprint, energy consumption, and multi-run variability).

## Running on Raspberry Pi 2 Model B (ARMv7, 1 GB RAM)

```bash
# 1. Copy the repository onto the Raspberry Pi and install dependencies
pip install torch numpy cryptography

# 2. Run the full 5-run benchmark across packet rates (50, 100, 250, 500 pkt/s)
#    with 20 simulated overlay peers and 60s measurement duration per trial
python3 benchmarks/pi_benchmark.py \
    --d-feat 19 \
    --runs 5 \
    --duration 60 \
    --peers 20 \
    --rates 50,100,250,500 \
    --threads 1 \
    --out results_r2/pi_benchmark/rpi2b_results.json
```

### Optional Hardware Power Measurement
If a USB inline power meter (e.g., UM25C / INA219) is connected during the benchmark, record the baseline idle draw ($P_{\text{idle}}$) for 60s before launching `pi_benchmark.py`, and record average active draw ($P_{\text{active}}$) during each rate sweep to compute direct incremental energy:
$$E_{\text{pkt}} = \frac{(P_{\text{active}} - P_{\text{idle}}) \cdot T_{\text{run}}}{N_{\text{pkts}}}.$$
When no hardware meter is attached, `pi_benchmark.py` reports a transparent power-envelope estimate calibrated to the published Raspberry Pi 2 Model B idle/active range (1.10 W idle, 2.00 W 4-core load).
