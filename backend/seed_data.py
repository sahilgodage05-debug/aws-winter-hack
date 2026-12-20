from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List


def build_seed_dataset(base_time: datetime | None = None) -> Dict[str, Any]:
    """Build realistic winter-fog multi-leg train dataset relative to base_time."""
    now = base_time or datetime.now(timezone.utc).replace(second=0, microsecond=0)

    # Train 1 arrives at CNB (Kanpur Central) in ~45 mins by default.
    # Train 2 departs CNB in ~65 mins -> 20 mins raw gap (SAFE under normal conditions).
    train_statuses: List[Dict[str, Any]] = [
        {
            "train_number": "12004",
            "train_name": "NDLS-LJN Swarna Shatabdi",
            "current_station": "ALIGARH JN (ALJN)",
            "arrival_station": "CNB",
            "arrival_platform": "1",
            "scheduled_arrival": (now + timedelta(minutes=45)).isoformat(),
            "predicted_arrival": (now + timedelta(minutes=45)).isoformat(),
            "delay_minutes": 0,
            "fog_active": False,
            "last_gps_update": (now - timedelta(minutes=4)).isoformat(),
            "status_note": "On time, clear visibility",
        },
        {
            "train_number": "12302",
            "train_name": "NDLS-HWH Rajdhani Express",
            "current_station": "TUNDLA JN (TDL)",
            "arrival_station": "CNB",
            "arrival_platform": "4",
            "scheduled_arrival": (now + timedelta(minutes=50)).isoformat(),
            "predicted_arrival": (now + timedelta(minutes=55)).isoformat(),
            "delay_minutes": 5,
            "fog_active": True,
            "last_gps_update": (now - timedelta(minutes=12)).isoformat(),
            "status_note": "Light mist near Tundla, GPS active",
        },
        {
            "train_number": "12556",
            "train_name": "Gorakhdham Superfast",
            "current_station": "ETAWAH JN (ETW)",
            "arrival_station": "CNB",
            "arrival_platform": "3",
            "scheduled_arrival": (now + timedelta(minutes=40)).isoformat(),
            "predicted_arrival": (now + timedelta(minutes=52)).isoformat(),
            "delay_minutes": 12,
            "fog_active": True,
            "last_gps_update": (now - timedelta(minutes=34)).isoformat(),
            "status_note": "Dense fog belt; GPS telemetry patchy",
        },
    ]

    backup_trains: List[Dict[str, Any]] = [
        {
            "train_number": "12420",
            "train_name": "Gomti Express",
            "origin_station": "CNB",
            "destination_station": "LKO",
            "scheduled_departure": (now + timedelta(minutes=65)).isoformat(),
            "scheduled_arrival": (now + timedelta(minutes=145)).isoformat(),
            "platform": "1",
        },
        {
            "train_number": "12180",
            "train_name": "Agra-Lucknow Intercity",
            "origin_station": "CNB",
            "destination_station": "LKO",
            "scheduled_departure": (now + timedelta(minutes=95)).isoformat(),
            "scheduled_arrival": (now + timedelta(minutes=180)).isoformat(),
            "platform": "2",
        },
        {
            "train_number": "15008",
            "train_name": "Krishak Express",
            "origin_station": "CNB",
            "destination_station": "LKO",
            "scheduled_departure": (now + timedelta(minutes=125)).isoformat(),
            "scheduled_arrival": (now + timedelta(minutes=215)).isoformat(),
            "platform": "5",
        },
        {
            "train_number": "22434",
            "train_name": "SUHL-CNB-LKO Vande Bharat",
            "origin_station": "CNB",
            "destination_station": "LKO",
            "scheduled_departure": (now + timedelta(minutes=160)).isoformat(),
            "scheduled_arrival": (now + timedelta(minutes=225)).isoformat(),
            "platform": "1",
        },
        {
            "train_number": "12560",
            "train_name": "Shiv Ganga Express",
            "origin_station": "CNB",
            "destination_station": "BSB",
            "scheduled_departure": (now + timedelta(minutes=75)).isoformat(),
            "scheduled_arrival": (now + timedelta(minutes=240)).isoformat(),
            "platform": "6",
        },
        {
            "train_number": "15160",
            "train_name": "Sarnath Express",
            "origin_station": "CNB",
            "destination_station": "BSB",
            "scheduled_departure": (now + timedelta(minutes=115)).isoformat(),
            "scheduled_arrival": (now + timedelta(minutes=295)).isoformat(),
            "platform": "4",
        },
        {
            "train_number": "12314",
            "train_name": "Sealdah Rajdhani",
            "origin_station": "CNB",
            "destination_station": "BSB",
            "scheduled_departure": (now + timedelta(minutes=150)).isoformat(),
            "scheduled_arrival": (now + timedelta(minutes=310)).isoformat(),
            "platform": "2",
        },
    ]

    trips: List[Dict[str, Any]] = [
        {
            "trip_id": "TRIP-DEMO-001",
            "passenger_name": "Aarav Sharma",
            "origin_station": "NDLS",
            "transfer_station": "CNB",
            "destination_station": "LKO",
            "train1_number": "12004",
            "train1_name": "NDLS-LJN Swarna Shatabdi",
            "train1_platform": "1",
            "train2_number": "12420",
            "train2_name": "Gomti Express",
            "train2_platform": "1",
            "train2_departure": (now + timedelta(minutes=65)).isoformat(),
            "mobility_mode": "standard",
            "status": "SAFE",
            "last_evaluated_at": now.isoformat(),
        }
    ]

    return {
        "trips": trips,
        "train_statuses": train_statuses,
        "backup_trains": backup_trains,
        "sns_alerts": [],
    }
