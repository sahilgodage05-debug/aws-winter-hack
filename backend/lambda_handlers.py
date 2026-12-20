from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from backend.risk_engine import (
    ConnectionEvaluation,
    evaluate_trip_connection,
    format_sns_alert,
    parse_iso_dt,
)
from backend.storage import BaseStorage, DynamoDBStorage, LocalJsonStorage, SNSPublisher


def get_runtime_dependencies(
    use_aws: Optional[bool] = None,
    store_path: str = "data/local_store.json",
) -> tuple[BaseStorage, SNSPublisher]:
    """Resolve storage and SNS publisher for either AWS Lambda or local mode."""
    if use_aws is None:
        use_aws = bool(os.environ.get("TRIPS_TABLE_NAME"))

    if use_aws:
        storage: BaseStorage = DynamoDBStorage()
        publisher = SNSPublisher(storage=storage)
    else:
        storage = LocalJsonStorage(store_path=store_path)
        publisher = SNSPublisher(storage=storage)
    return storage, publisher


def run_health_check_cycle(
    storage: BaseStorage,
    publisher: SNSPublisher,
    trip_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Evaluate one or all active trips, update status, and fire SNS on SAFE -> AT RISK."""
    eval_time = now or datetime.now(timezone.utc)
    trips = [storage.get_trip(trip_id)] if trip_id else storage.list_trips()
    backup_trains = storage.list_backup_trains()
    results: List[Dict[str, Any]] = []

    for trip in trips:
        if not trip:
            continue
        train1_status = storage.get_train_status(trip["train1_number"])
        if not train1_status:
            continue

        evaluation: ConnectionEvaluation = evaluate_trip_connection(
            trip=trip,
            train1_status=train1_status,
            backup_trains=backup_trains,
            now=eval_time,
        )

        alert_payload = None
        if evaluation.shifted_to_at_risk:
            subject, message = format_sns_alert(trip, evaluation)
            alert_payload = publisher.publish(
                subject=subject,
                message=message,
                trip_id=trip["trip_id"],
            )

        updated_trip = dict(trip)
        updated_trip["status"] = evaluation.status
        updated_trip["last_evaluated_at"] = evaluation.evaluated_at
        updated_trip["last_margin_minutes"] = evaluation.margin_minutes
        updated_trip["last_risk_score"] = evaluation.risk_score
        storage.save_trip(updated_trip)

        result = evaluation.to_dict()
        result["sns_alert_sent"] = bool(alert_payload)
        if alert_payload:
            result["sns_alert"] = alert_payload
        results.append(result)

    return results


def simulate_dense_fog_delay(
    storage: BaseStorage,
    publisher: SNSPublisher,
    train_number: str,
    delay_increase_minutes: int = 18,
    gps_stale_minutes: int = 38,
    trip_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Simulate dense winter fog: add train delay, mark GPS patchy/stale, and run check."""
    current_time = now or datetime.now(timezone.utc)
    status = storage.get_train_status(train_number)
    if not status:
        raise ValueError(f"Train status not found for train_number={train_number}")

    scheduled_dt = parse_iso_dt(status["scheduled_arrival"])
    new_delay = int(status.get("delay_minutes", 0)) + int(delay_increase_minutes)
    new_predicted = scheduled_dt + timedelta(minutes=new_delay)

    updated_status = dict(status)
    updated_status["fog_active"] = True
    updated_status["delay_minutes"] = new_delay
    updated_status["predicted_arrival"] = new_predicted.isoformat()
    updated_status["last_gps_update"] = (
        current_time - timedelta(minutes=gps_stale_minutes)
    ).isoformat()
    updated_status["status_note"] = (
        f"DENSE FOG ALERT: +{new_delay}m delay; GPS stale for {gps_stale_minutes}m"
    )
    storage.save_train_status(updated_status)

    evaluations = run_health_check_cycle(
        storage=storage,
        publisher=publisher,
        trip_id=trip_id,
        now=current_time,
    )
    return {
        "train_status": updated_status,
        "evaluations": evaluations,
    }


def _api_response(status_code: int, body: Any) -> Dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body),
    }


def scheduled_health_check_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """AWS Lambda handler triggered every 5 mins by EventBridge (or manually)."""
    storage, publisher = get_runtime_dependencies()
    trip_id = None
    if isinstance(event, dict):
        trip_id = event.get("trip_id")
        if not trip_id and isinstance(event.get("queryStringParameters"), dict):
            trip_id = event["queryStringParameters"].get("trip_id")

    results = run_health_check_cycle(storage=storage, publisher=publisher, trip_id=trip_id)
    payload = {"evaluated_count": len(results), "results": results}
    if isinstance(event, dict) and "httpMethod" in event:
        return _api_response(200, payload)
    return payload


def simulate_fog_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """AWS Lambda handler for manual 'Simulate Dense Fog Delay' live demo trigger."""
    storage, publisher = get_runtime_dependencies()
    body = event
    if isinstance(event, dict) and isinstance(event.get("body"), str):
        body = json.loads(event["body"] or "{}")

    train_number = str(body.get("train_number", "12004"))
    delay_increase = int(body.get("delay_increase_minutes", 18))
    gps_stale = int(body.get("gps_stale_minutes", 38))
    trip_id = body.get("trip_id")

    outcome = simulate_dense_fog_delay(
        storage=storage,
        publisher=publisher,
        train_number=train_number,
        delay_increase_minutes=delay_increase,
        gps_stale_minutes=gps_stale,
        trip_id=trip_id,
    )
    if isinstance(event, dict) and "httpMethod" in event:
        return _api_response(200, outcome)
    return outcome
