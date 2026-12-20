# FogRail: Fog-Resilient Multi-Leg Train Connection Risk & Alert System

An intelligent AWS-native (EventBridge + Lambda + DynamoDB + SNS) + Streamlit connection risk engine for winter fog rail travel.

## Core Features
1. **Dynamic Platform-Transfer Buffer:**
   - Same Platform: `3 mins`
   - Foot-Over-Bridge: `8 mins`
   - Heavy Luggage / Elderly Mode: `15 mins`
2. **Patchy-Data & Fog Uncertainty Engine:**
   - If Train 1's live GPS hasn't updated in `30+ mins` during active fog, automatically adds `+15 mins` (30–44m stale) or `+20 mins` (45m+ stale) uncertainty buffer.
3. **Instant SNS Alert + Next-2-Trains Finder:**
   - When `Train 2 Departure - (Train 1 Predicted Arrival + Total Buffer) < 0` and the trip shifts `SAFE -> AT RISK`, Amazon SNS fires an alert with the next 2 available connecting trains and platform numbers.

## Project Structure
- `backend/risk_engine.py` — Core risk-scoring algorithm, buffers, and next-train matcher
- `backend/storage.py` — Dual-mode persistence (`DynamoDBStorage` for AWS, `LocalJsonStorage` for offline/demo) & `SNSPublisher`
- `backend/lambda_handlers.py` — AWS Lambda handlers (`scheduled_health_check_handler`, `simulate_fog_handler`)
- `backend/seed_data.py` — Seeded winter fog corridor dataset & DynamoDB seeder
- `frontend/app.py` — Streamlit dashboard with Connection Risk Gauge & "Simulate Dense Fog Delay"
- `template.yaml` — AWS SAM template (DynamoDB tables, EventBridge 5-min rule, Lambda functions, SNS topic)
- `tests/test_risk_engine.py` — Automated `pytest` suite

## Quick Start (Local Demo)
```powershell
pip install -r requirements.txt
pytest
streamlit run frontend/app.py
```

## Deploy to AWS (SAM)
```powershell
sam build
sam deploy --guided --parameter-overrides AlertEmail=your-email@example.com
```
After deploying, seed the DynamoDB tables:
```powershell
python -c "from backend.storage import seed_dynamodb_tables; seed_dynamodb_tables('FogRail-ActiveTrips','FogRail-TrainStatusLogs','FogRail-BackupTrains','ap-south-1')"
```
