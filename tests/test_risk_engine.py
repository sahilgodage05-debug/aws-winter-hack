from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.lambda_handlers import run_health_check_cycle, simulate_dense_fog_delay
from backend.risk_engine import (
    MobilityMode,
    TransferType,
    compute_fog_uncertainty_buffer,
    compute_platform_transfer_buffer,
    evaluate_trip_connection,
)
from backend.seed_data import build_seed_dataset
from backend.storage import LocalJsonStorage, SNSPublisher


def test_dynamic_platform_transfer_buffers():
    buf, ttype = compute_platform_transfer_buffer("1", "1", MobilityMode.STANDARD.value)
    assert buf == 3
    assert ttype == TransferType.SAME_PLATFORM

    buf, ttype = compute_platform_transfer_buffer("1", "4", MobilityMode.STANDARD.value)
    assert buf == 8
    assert ttype == TransferType.FOOT_OVER_BRIDGE

    buf, ttype = compute_platform_transfer_buffer("1", "1", MobilityMode.HEAVY_LUGGAGE_ELDERLY.value)
    assert buf == 15
    assert ttype == TransferType.HEAVY_LUGGAGE_ELDERLY


def test_fog_uncertainty_buffer_rules():
    now = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)

    # Clear weather -> 0 penalty even if GPS is old
    buf, age = compute_fog_uncertainty_buffer(False, now - timedelta(minutes=40), now=now)
    assert buf == 0
    assert age == 40

    # Fog active, GPS fresh (< 30 mins) -> 0 penalty
    buf, age = compute_fog_uncertainty_buffer(True, now - timedelta(minutes=20), now=now)
    assert buf == 0
    assert age == 20

    # Fog active, GPS stale 30-44 mins -> +15 mins
    buf, age = compute_fog_uncertainty_buffer(True, now - timedelta(minutes=35), now=now)
    assert buf == 15
    assert age == 35

    # Fog active, GPS stale 45+ mins -> +20 mins
    buf, age = compute_fog_uncertainty_buffer(True, now - timedelta(minutes=50), now=now)
    assert buf == 20
    assert age == 50


def test_safe_to_at_risk_transition_and_next_two_trains(tmp_path):
    now = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    store_file = tmp_path / "store.json"
    storage = LocalJsonStorage(store_path=store_file)
    dataset = build_seed_dataset(base_time=now)
    storage._write(dataset)
    publisher = SNSPublisher(storage=storage)

    # Initially SAFE: Train 1 arrives +45m, Train 2 departs +65m, Same PF = 3m -> margin = +17m
    initial_evals = run_health_check_cycle(storage=storage, publisher=publisher, now=now)
    assert len(initial_evals) == 1
    assert initial_evals[0]["status"] == "SAFE"
    assert initial_evals[0]["margin_minutes"] == 17
    assert initial_evals[0]["sns_alert_sent"] is False

    # Simulate dense fog: +18m delay (arrives +63m), GPS stale 38m (+15m fog buffer), PF buffer 3m
    # Required ready = +63 + 15 + 3 = +81m vs Train 2 dep +65m -> margin = -16m (AT RISK)
    sim = simulate_dense_fog_delay(
        storage=storage,
        publisher=publisher,
        train_number="12004",
        delay_increase_minutes=18,
        gps_stale_minutes=38,
        trip_id="TRIP-DEMO-001",
        now=now,
    )
    eval_res = sim["evaluations"][0]
    assert eval_res["status"] == "AT RISK"
    assert eval_res["shifted_to_at_risk"] is True
    assert eval_res["fog_uncertainty_buffer_minutes"] == 15
    assert eval_res["margin_minutes"] == -16
    assert eval_res["sns_alert_sent"] is True
    assert len(eval_res["next_connecting_trains"]) == 2
    assert eval_res["next_connecting_trains"][0]["train_number"] == "12180"
    assert eval_res["next_connecting_trains"][1]["train_number"] == "15008"

    # Subsequent check while already AT RISK should NOT re-fire duplicate SNS alert
    second_evals = run_health_check_cycle(storage=storage, publisher=publisher, now=now)
    assert second_evals[0]["status"] == "AT RISK"
    assert second_evals[0]["shifted_to_at_risk"] is False
    assert second_evals[0]["sns_alert_sent"] is False
    assert len(storage.list_alerts()) == 1


def test_evaluate_trip_connection_direct():
    now = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    dataset = build_seed_dataset(base_time=now)
    trip = dict(dataset["trips"][0])
    trip["mobility_mode"] = MobilityMode.HEAVY_LUGGAGE_ELDERLY.value
    status = dataset["train_statuses"][0]

    res = evaluate_trip_connection(trip, status, dataset["backup_trains"], now=now)
    # 65 - (45 + 15) = +5m -> SAFE
    assert res.platform_buffer_minutes == 15
    assert res.margin_minutes == 5
    assert res.status == "SAFE"
