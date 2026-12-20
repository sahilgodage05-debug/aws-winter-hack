from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class MobilityMode(str, Enum):
    STANDARD = "standard"
    HEAVY_LUGGAGE_ELDERLY = "heavy_luggage_elderly"


class TransferType(str, Enum):
    SAME_PLATFORM = "same_platform"
    FOOT_OVER_BRIDGE = "foot_over_bridge"
    HEAVY_LUGGAGE_ELDERLY = "heavy_luggage_elderly"


PLATFORM_BUFFER_MINUTES = {
    TransferType.SAME_PLATFORM: 3,
    TransferType.FOOT_OVER_BRIDGE: 8,
    TransferType.HEAVY_LUGGAGE_ELDERLY: 15,
}

FOG_STALE_THRESHOLD_MINUTES = 30
FOG_BUFFER_BASE_MINUTES = 15
FOG_BUFFER_SEVERE_MINUTES = 20
FOG_SEVERE_STALE_MINUTES = 45


def parse_iso_dt(value: str | datetime) -> datetime:
    """Parse an ISO-8601 timestamp string or return timezone-aware datetime."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    normalized = value.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def compute_platform_transfer_buffer(
    train1_platform: str,
    train2_platform: str,
    mobility_mode: str = MobilityMode.STANDARD.value,
) -> tuple[int, TransferType]:
    """Compute realistic platform-transfer buffer in minutes.

    - Heavy Luggage / Elderly Mode = 15 mins
    - Same Platform (standard mobility) = 3 mins
    - Foot-Over-Bridge (different platforms, standard mobility) = 8 mins
    """
    if mobility_mode == MobilityMode.HEAVY_LUGGAGE_ELDERLY.value:
        return (
            PLATFORM_BUFFER_MINUTES[TransferType.HEAVY_LUGGAGE_ELDERLY],
            TransferType.HEAVY_LUGGAGE_ELDERLY,
        )

    p1 = str(train1_platform).strip().upper()
    p2 = str(train2_platform).strip().upper()
    if p1 == p2:
        return (
            PLATFORM_BUFFER_MINUTES[TransferType.SAME_PLATFORM],
            TransferType.SAME_PLATFORM,
        )
    return (
        PLATFORM_BUFFER_MINUTES[TransferType.FOOT_OVER_BRIDGE],
        TransferType.FOOT_OVER_BRIDGE,
    )


def compute_fog_uncertainty_buffer(
    fog_active: bool,
    last_gps_update: str | datetime,
    now: Optional[datetime] = None,
) -> tuple[int, int]:
    """Compute patchy-data fog uncertainty penalty (15-20 mins) and GPS age in minutes.

    If fog is active and Train 1's live GPS hasn't updated in 30+ minutes,
    adds +15 mins (30-44 mins stale) or +20 mins (45+ mins stale).
    """
    current_time = parse_iso_dt(now) if now else datetime.now(timezone.utc)
    last_update_dt = parse_iso_dt(last_gps_update)
    gps_age_minutes = max(0, int((current_time - last_update_dt).total_seconds() // 60))

    if not fog_active or gps_age_minutes < FOG_STALE_THRESHOLD_MINUTES:
        return 0, gps_age_minutes

    if gps_age_minutes >= FOG_SEVERE_STALE_MINUTES:
        return FOG_BUFFER_SEVERE_MINUTES, gps_age_minutes
    return FOG_BUFFER_BASE_MINUTES, gps_age_minutes


def find_next_connecting_trains(
    backup_trains: List[Dict[str, Any]],
    transfer_station: str,
    destination_station: str,
    earliest_catchable_time: datetime,
    exclude_train_number: str,
    limit: int = 2,
) -> List[Dict[str, Any]]:
    """Return the next `limit` available connecting trains after earliest_catchable_time."""
    station_norm = transfer_station.strip().upper()
    dest_norm = destination_station.strip().upper()
    excluded = str(exclude_train_number).strip().upper()

    candidates: List[tuple[datetime, Dict[str, Any]]] = []
    for train in backup_trains:
        if str(train.get("train_number", "")).strip().upper() == excluded:
            continue
        if str(train.get("origin_station", "")).strip().upper() != station_norm:
            continue
        if str(train.get("destination_station", "")).strip().upper() != dest_norm:
            continue

        dep_dt = parse_iso_dt(train["scheduled_departure"])
        if dep_dt >= earliest_catchable_time:
            candidates.append((dep_dt, train))

    candidates.sort(key=lambda item: item[0])
    return [item[1] for item in candidates[:limit]]


def compute_risk_score(margin_minutes: float) -> int:
    """Map connection margin (minutes) to a 0-100 risk score for the gauge."""
    if margin_minutes <= -15:
        return 100
    if margin_minutes < 0:
        # -15 -> 100, -1 -> 72
        return min(100, max(70, int(round(70 + abs(margin_minutes) * 2))))
    if margin_minutes <= 10:
        # 0 -> 68, 10 -> 35
        return max(35, int(round(68 - margin_minutes * 3.3)))
    if margin_minutes <= 30:
        # 11 -> 33, 30 -> 10
        return max(10, int(round(35 - (margin_minutes - 10) * 1.25)))
    return 5


@dataclass
class ConnectionEvaluation:
    trip_id: str
    previous_status: str
    status: str
    shifted_to_at_risk: bool
    margin_minutes: int
    risk_score: int
    platform_buffer_minutes: int
    transfer_type: str
    fog_uncertainty_buffer_minutes: int
    total_transfer_buffer_minutes: int
    gps_age_minutes: int
    fog_active: bool
    train1_predicted_arrival: str
    train1_effective_arrival: str
    train2_departure: str
    next_connecting_trains: List[Dict[str, Any]]
    evaluated_at: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def evaluate_trip_connection(
    trip: Dict[str, Any],
    train1_status: Dict[str, Any],
    backup_trains: List[Dict[str, Any]],
    now: Optional[datetime] = None,
) -> ConnectionEvaluation:
    """Evaluate multi-leg connection risk for a trip and return structured assessment."""
    eval_time = parse_iso_dt(now) if now else datetime.now(timezone.utc)

    predicted_arrival_dt = parse_iso_dt(train1_status["predicted_arrival"])
    train2_departure_dt = parse_iso_dt(trip["train2_departure"])

    platform_buffer, transfer_type = compute_platform_transfer_buffer(
        train1_platform=train1_status.get("arrival_platform", trip.get("train1_platform", "1")),
        train2_platform=trip.get("train2_platform", "2"),
        mobility_mode=trip.get("mobility_mode", MobilityMode.STANDARD.value),
    )

    fog_active = bool(train1_status.get("fog_active", False))
    fog_buffer, gps_age_minutes = compute_fog_uncertainty_buffer(
        fog_active=fog_active,
        last_gps_update=train1_status["last_gps_update"],
        now=eval_time,
    )

    total_buffer = platform_buffer + fog_buffer
    effective_arrival_dt = predicted_arrival_dt + timedelta(minutes=fog_buffer)
    required_ready_dt = predicted_arrival_dt + timedelta(minutes=total_buffer)

    margin_minutes = int((train2_departure_dt - required_ready_dt).total_seconds() // 60)
    previous_status = str(trip.get("status", "SAFE"))
    new_status = "AT RISK" if margin_minutes < 0 else "SAFE"
    shifted_to_at_risk = previous_status != "AT RISK" and new_status == "AT RISK"

    next_trains: List[Dict[str, Any]] = []
    if new_status == "AT RISK":
        next_trains = find_next_connecting_trains(
            backup_trains=backup_trains,
            transfer_station=trip["transfer_station"],
            destination_station=trip["destination_station"],
            earliest_catchable_time=required_ready_dt,
            exclude_train_number=trip["train2_number"],
            limit=2,
        )

    return ConnectionEvaluation(
        trip_id=str(trip["trip_id"]),
        previous_status=previous_status,
        status=new_status,
        shifted_to_at_risk=shifted_to_at_risk,
        margin_minutes=margin_minutes,
        risk_score=compute_risk_score(margin_minutes),
        platform_buffer_minutes=platform_buffer,
        transfer_type=transfer_type.value,
        fog_uncertainty_buffer_minutes=fog_buffer,
        total_transfer_buffer_minutes=total_buffer,
        gps_age_minutes=gps_age_minutes,
        fog_active=fog_active,
        train1_predicted_arrival=predicted_arrival_dt.isoformat(),
        train1_effective_arrival=effective_arrival_dt.isoformat(),
        train2_departure=train2_departure_dt.isoformat(),
        next_connecting_trains=next_trains,
        evaluated_at=eval_time.isoformat(),
    )


def format_sns_alert(
    trip: Dict[str, Any],
    evaluation: ConnectionEvaluation,
) -> tuple[str, str]:
    """Build SNS subject and body for an AT RISK connection alert."""
    subject = (
        f"[FOG ALERT] Connection AT RISK: {trip['train1_number']} -> {trip['train2_number']} "
        f"at {trip['transfer_station']}"
    )

    lines = [
        f"Trip ID: {trip['trip_id']}",
        f"Passenger Mode: {trip.get('mobility_mode', 'standard')}",
        f"Route: {trip.get('origin_station', '')} -> {trip['transfer_station']} -> {trip['destination_station']}",
        "",
        f"Train 1 ({trip['train1_number']} - {trip.get('train1_name', '')}) Predicted Arrival: {evaluation.train1_predicted_arrival}",
        f"Train 2 ({trip['train2_number']} - {trip.get('train2_name', '')}) Departure: {evaluation.train2_departure} (Platform {trip.get('train2_platform', '?')})",
        "",
        "Buffer Breakdown:",
        f"  - Dynamic Platform Transfer Buffer ({evaluation.transfer_type}): +{evaluation.platform_buffer_minutes} mins",
        f"  - Fog Uncertainty Buffer (Fog={evaluation.fog_active}, GPS stale={evaluation.gps_age_minutes}m): +{evaluation.fog_uncertainty_buffer_minutes} mins",
        f"  - Total Required Buffer: {evaluation.total_transfer_buffer_minutes} mins",
        f"  - Connection Margin: {evaluation.margin_minutes} mins (AT RISK)",
        "",
        "Next Available Connecting Trains:",
    ]

    if evaluation.next_connecting_trains:
        for idx, t in enumerate(evaluation.next_connecting_trains, start=1):
            lines.append(
                f"  {idx}. {t['train_number']} ({t['train_name']}) | "
                f"Dep: {t['scheduled_departure']} | Arr: {t['scheduled_arrival']} | "
                f"Platform: {t['platform']}"
            )
    else:
        lines.append("  No later connecting trains found for today.")

    return subject, "\n".join(lines)
