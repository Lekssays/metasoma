# Metasoma

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25729655.svg)](https://doi.org/10.5281/zenodo.25729655)

Metasoma detects IoT botnets in their early spreading phase without a central monitor. Each device runs a small
recurrent model on the packets it sends and receives, and shares compact device embeddings with a few peers over a
gossip overlay. A learned merger combines a device's own embeddings with the ones it receives. Ed25519 signatures, a
forgery detector and bounded provenance protect the shared embeddings.

This repository holds the training and evaluation code, the archived results, a runtime benchmark, and the Go and
C++ prototype for on-device deployment.

## Repository layout

| Path | Contents |
|---|---|
| `configs/default.yaml` | All hyperparameters, dataset paths and seeds |
| `training/` | Data splitting, models, experiment runner (`run_experiments.py`), security evaluation (`security_eval.py`), dataset preprocessing (`preprocess_*.py`) |
| `tests/` | Tests for data leakage and metric consistency |
| `scripts/` | Table and figure generation, per-host packet rate analysis |
| `benchmarks/` | Single-core runtime benchmark and an offline Raspberry Pi package |
| `results_r2/` | Archived results: per-seed JSON, logs, checkpoints, figures, benchmark runs |
| `inference/` | On-device inference (C++ with LibTorch, driven from Go) |
| `gossip/`, `autopeering/` | Go implementations of embedding gossip and peer selection |
| `simulator/` | Generator for a Docker Compose network of prototype peers |

## Requirements

- Python 3.10 or later and the packages in `requirements.txt`. A CUDA GPU speeds up training but is optional.
- `tshark`, only to convert the raw packet captures into CSV.
- Tested on Linux x86_64 with Python 3.10 and PyTorch 2.13.

```bash
pip install -r requirements.txt
```

## Quick start

These steps use only the archived results and need no dataset. Each takes under a minute.

Run the tests:

```bash
pytest tests/test_no_leakage.py
```

On a fresh clone, 6 tests pass and 4 are skipped. The skipped tests need the raw datasets in `data/raw/`.

Check the archived results and regenerate the tables and figures:

```bash
python scripts/generate_tables.py
```

The script checks the consistency of every result file in `results_r2/`, then writes the figures to
`results_r2/figures/` and a summary to `results_r2/tables/verified_summary.md`.

Run a short runtime benchmark:

```bash
python benchmarks/pi_benchmark.py --d-feat 19 --runs 2 --duration 5 --peers 20 --rates 50,100 \
    --threads 1 --out smoke.json
```

It prints per-component latencies and, for each packet rate, the achieved rate, CPU load, memory and gossip
bandwidth.

## Datasets

The experiments use three public datasets:

- Kitsune, Mirai capture (Mirsky et al., NDSS 2018)
- MedBIoT, Bashlite, Mirai and Torii captures (Guerra-Manzanares et al., ICISSP 2020)
- IoT-23, Zeek `conn.log.labeled` files (Garcia et al., 2020, [doi:10.5281/zenodo.4743746](https://doi.org/10.5281/zenodo.4743746))

Download them, then convert them into the CSV format the code reads:

| Dataset | Input location (default) | Command | Output |
|---|---|---|---|
| Kitsune | `data/raw_sources/kitsune/Mirai_pcap.pcap` and `mirai_labels.csv` | `python training/preprocess_kitsune.py` | `data/raw/kitsune_csv/` |
| MedBIoT | `data/raw_sources/medbiot/` | `python training/preprocess_medbiot.py` | `data/raw/medbiot_csv/` |
| IoT-23 | `data/raw_sources/iot23/<capture>/bro/conn.log.labeled` | `python training/preprocess_iot23.py` | `data/raw/iot23/` |

The environment variables `KITSUNE_PCAP_PATH`, `KITSUNE_LABELS_PATH`, `MEDBIOT_PCAP_DIR` and `IOT23_RAW_DIR`
override the input locations. `configs/default.yaml` lists which IoT-23 captures belong to which malware family.

## Running the experiments

Each suite trains and evaluates its models for the seeds given, and writes `results_r2/<suite>/results.json`:

```bash
python training/run_experiments.py <suite> --gpu 0 --seeds 42,123,456
```

| Suite | What it evaluates |
|---|---|
| `core_kitsune` | Metasoma and centralized LiMNet on Kitsune |
| `baselines_kitsune` | Baselines on Kitsune (local, federated, voting, packet-only) and Metasoma with mean or max merging |
| `indist_all` | Training and testing on Kitsune and MedBIoT together |
| `transfer_lofo` | Transfer to a MedBIoT family left out of training |
| `transfer_iot23` | Zero-shot transfer to IoT-23 |
| `gossip_freq` | Effect of the gossip interval |

The security evaluation covers embedding forgery attacks and the storage and bandwidth cost of provenance:

```bash
python training/security_eval.py all --gpu 0      # or: forgery, provenance
```

After a run, `python scripts/generate_tables.py` rebuilds the tables and figures from the new results.

## Runtime benchmark

`benchmarks/pi_benchmark.py` measures per-packet latency, throughput, CPU load, memory and gossip bandwidth on one
CPU thread, with simulated peers over loopback. The full run used for the archived results:

```bash
python benchmarks/pi_benchmark.py --d-feat 19 --runs 5 --duration 10 --peers 20 \
    --rates 50,100,250,500 --threads 1 --out results.json
```

To run it on a Raspberry Pi without network access or package installation, build the offline package with
`benchmarks/pi_package/build.sh` (see `benchmarks/pi_package/README.md`). It needs 64-bit Raspberry Pi OS.
`results_r2/system_benchmark_rpi3b/` holds a run on a Raspberry Pi 3 Model B, and its `SPECS.md` describes the
platform and how to repeat it.

## Deployment prototype

The prototype runs Metasoma on real devices. `inference/` runs the exported TorchScript models through LibTorch and
reads packets per device. `gossip/` exchanges embeddings between peers, and `autopeering/` selects peers. The
`Dockerfile` builds an image with LibTorch and the Go toolchain. `simulator/generator.py -p <N>` writes a Docker
Compose file for a network of `N` such peers.

## Citation

To cite this code, use the archived release:

```bibtex
@software{lekssays2026metasoma_code,
  author    = {Lekssays, Ahmed and Giaretta, Lodovico and Carminati, Barbara and Ferrari, Elena and Girdzijauskas, {\v{S}}ar{\={u}}nas},
  title     = {Metasoma: Decentralized and Collaborative Early-Stage Detection of {IoT} Botnets},
  year      = {2026},
  publisher = {Zenodo},
  doi       = {10.5281/zenodo.25729655},
  url       = {https://doi.org/10.5281/zenodo.25729655}
}
```

## License

GNU General Public License v3.0. See `LICENSE`.
