from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.seed_data import build_seed_dataset


class BaseStorage:
    """Abstract storage interface for trips, train statuses, backup schedules, and alerts."""

    def list_trips(self) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def get_trip(self, trip_id: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def save_trip(self, trip: Dict[str, Any]) -> None:
        raise NotImplementedError

    def list_train_statuses(self) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def get_train_status(self, train_number: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def save_train_status(self, status: Dict[str, Any]) -> None:
        raise NotImplementedError

    def list_backup_trains(self) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def record_alert(self, alert: Dict[str, Any]) -> None:
        raise NotImplementedError

    def list_alerts(self) -> List[Dict[str, Any]]:
        raise NotImplementedError


class LocalJsonStorage(BaseStorage):
    """Local JSON-backed store for offline demo & testing without AWS credentials."""

    def __init__(self, store_path: str | Path = "data/local_store.json") -> None:
        self.store_path = Path(store_path)
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.store_path.exists():
            self.reset_with_seed()

    def _read(self) -> Dict[str, Any]:
        with self.store_path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def _write(self, data: Dict[str, Any]) -> None:
        with self.store_path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)

    def reset_with_seed(self) -> Dict[str, Any]:
        data = build_seed_dataset()
        self._write(data)
        return data

    def list_trips(self) -> List[Dict[str, Any]]:
        return self._read().get("trips", [])

    def get_trip(self, trip_id: str) -> Optional[Dict[str, Any]]:
        for trip in self.list_trips():
            if trip["trip_id"] == trip_id:
                return trip
        return None

    def save_trip(self, trip: Dict[str, Any]) -> None:
        data = self._read()
        trips = data.get("trips", [])
        for idx, existing in enumerate(trips):
            if existing["trip_id"] == trip["trip_id"]:
                trips[idx] = trip
                break
        else:
            trips.append(trip)
        data["trips"] = trips
        self._write(data)

    def list_train_statuses(self) -> List[Dict[str, Any]]:
        return self._read().get("train_statuses", [])

    def get_train_status(self, train_number: str) -> Optional[Dict[str, Any]]:
        for status in self.list_train_statuses():
            if str(status["train_number"]) == str(train_number):
                return status
        return None

    def save_train_status(self, status: Dict[str, Any]) -> None:
        data = self._read()
        statuses = data.get("train_statuses", [])
        for idx, existing in enumerate(statuses):
            if str(existing["train_number"]) == str(status["train_number"]):
                statuses[idx] = status
                break
        else:
            statuses.append(status)
        data["train_statuses"] = statuses
        self._write(data)

    def list_backup_trains(self) -> List[Dict[str, Any]]:
        return self._read().get("backup_trains", [])

    def record_alert(self, alert: Dict[str, Any]) -> None:
        data = self._read()
        alerts = data.get("sns_alerts", [])
        alerts.insert(0, alert)
        data["sns_alerts"] = alerts[:50]
        self._write(data)

    def list_alerts(self) -> List[Dict[str, Any]]:
        return self._read().get("sns_alerts", [])


class DynamoDBStorage(BaseStorage):
    """Amazon DynamoDB-backed storage for production AWS Lambda execution."""

    def __init__(
        self,
        trips_table: Optional[str] = None,
        train_status_table: Optional[str] = None,
        backup_trains_table: Optional[str] = None,
        region_name: Optional[str] = None,
    ) -> None:
        import boto3

        self.dynamodb = boto3.resource(
            "dynamodb",
            region_name=region_name or os.environ.get("AWS_REGION", "ap-south-1"),
        )
        self.trips_table = self.dynamodb.Table(
            trips_table or os.environ["TRIPS_TABLE_NAME"]
        )
        self.train_status_table = self.dynamodb.Table(
            train_status_table or os.environ["TRAIN_STATUS_TABLE_NAME"]
        )
        self.backup_trains_table = self.dynamodb.Table(
            backup_trains_table or os.environ["BACKUP_TRAINS_TABLE_NAME"]
        )
        self._alerts_cache: List[Dict[str, Any]] = []

    def list_trips(self) -> List[Dict[str, Any]]:
        return self.trips_table.scan().get("Items", [])

    def get_trip(self, trip_id: str) -> Optional[Dict[str, Any]]:
        return self.trips_table.get_item(Key={"trip_id": trip_id}).get("Item")

    def save_trip(self, trip: Dict[str, Any]) -> None:
        self.trips_table.put_item(Item=trip)

    def list_train_statuses(self) -> List[Dict[str, Any]]:
        return self.train_status_table.scan().get("Items", [])

    def get_train_status(self, train_number: str) -> Optional[Dict[str, Any]]:
        return self.train_status_table.get_item(
            Key={"train_number": str(train_number)}
        ).get("Item")

    def save_train_status(self, status: Dict[str, Any]) -> None:
        self.train_status_table.put_item(Item=status)

    def list_backup_trains(self) -> List[Dict[str, Any]]:
        return self.backup_trains_table.scan().get("Items", [])

    def record_alert(self, alert: Dict[str, Any]) -> None:
        self._alerts_cache.insert(0, alert)

    def list_alerts(self) -> List[Dict[str, Any]]:
        return self._alerts_cache


class SNSPublisher:
    """Publishes real SNS notifications when TOPIC_ARN is set, or logs locally."""

    def __init__(self, topic_arn: Optional[str] = None, storage: Optional[BaseStorage] = None) -> None:
        self.topic_arn = topic_arn or os.environ.get("ALERT_SNS_TOPIC_ARN")
        self.storage = storage

    def publish(self, subject: str, message: str, trip_id: str) -> Dict[str, Any]:
        timestamp = datetime.now(timezone.utc).isoformat()
        payload = {
            "trip_id": trip_id,
            "subject": subject,
            "message": message,
            "published_at": timestamp,
            "delivery_mode": "aws_sns" if self.topic_arn else "local_simulation",
        }

        if self.topic_arn:
            import boto3

            sns = boto3.client(
                "sns",
                region_name=os.environ.get("AWS_REGION", "ap-south-1"),
            )
            resp = sns.publish(
                TopicArn=self.topic_arn,
                Subject=subject[:100],
                Message=message,
            )
            payload["message_id"] = resp.get("MessageId")

        if self.storage is not None:
            self.storage.record_alert(payload)

        return payload


def seed_dynamodb_tables(
    trips_table: str,
    train_status_table: str,
    backup_trains_table: str,
    region_name: str = "ap-south-1",
) -> None:
    """Populate DynamoDB tables with initial hackathon demo data."""
    storage = DynamoDBStorage(
        trips_table=trips_table,
        train_status_table=train_status_table,
        backup_trains_table=backup_trains_table,
        region_name=region_name,
    )
    dataset = build_seed_dataset()
    for status in dataset["train_statuses"]:
        storage.save_train_status(status)
    for trip in dataset["trips"]:
        storage.save_trip(trip)
    for backup in dataset["backup_trains"]:
        storage.backup_trains_table.put_item(Item=backup)
