#!/bin/sh
set -e
uvicorn api:app --host 0.0.0.0 --port 8000 &
exec streamlit run app.py --server.port=${PORT:-8501} --server.address=0.0.0.0 --server.headless=true
