# LLM Scored Verilog Responses

This project runs three registered Verilog LLM agents, validates each RTL candidate through AMD Vivado tools, calculates deterministic scores, requests judge feedback, updates Elo ratings, and saves complete experiment artifacts.

## Install

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Edit `.env` with valid model IDs, API credentials, the Vivado `bin` directory, and the FPGA part.

## Start Prefect

```powershell
.\.venv\Scripts\prefect.exe server start
```

In another PowerShell window:

```powershell
.\.venv\Scripts\prefect.exe config set PREFECT_API_URL=http://127.0.0.1:4200/api
```

Optionally restrict Vivado to one concurrent task:

```powershell
.\.venv\Scripts\prefect.exe concurrency-limit create vivado 1
```

## Run simulation only

```powershell
.\.venv\Scripts\python.exe orchestrator.py --skip-synthesis
```

## Run the full pipeline

```powershell
.\.venv\Scripts\python.exe orchestrator.py
```

Outputs are written to `runs/`, `results/`, and `data/eloRatings.json`.
