"""Pure-Python AWS infrastructure deployer using boto3 (no AWS CLI or SAM CLI required).

Provisions:
1. DynamoDB Tables: FogRail-ActiveTrips, FogRail-TrainStatusLogs, FogRail-BackupTrains
2. SNS Topic: FogRail-ConnectionAlerts (+ optional email subscription)
3. IAM Execution Role for AWS Lambda
4. Lambda Functions: FogRail-HealthCheck & FogRail-SimulateFog (with Function URLs)
5. EventBridge Rule: FogRail-5MinHealthCheck (rate(5 minutes))
"""
from __future__ import annotations

import argparse
import io
import json
import os
import time
import zipfile
from pathlib import Path
from typing import Optional

import boto3
from botocore.exceptions import ClientError

from backend.storage import seed_dynamodb_tables

ROOT_DIR = Path(__file__).resolve().parent.parent


def _ensure_dynamodb_table(client, table_name: str, pk_name: str) -> None:
    try:
        client.describe_table(TableName=table_name)
        print(f"[DynamoDB] Table exists: {table_name}")
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        print(f"[DynamoDB] Creating table: {table_name}")
        client.create_table(
            TableName=table_name,
            AttributeDefinitions=[{"AttributeName": pk_name, "AttributeType": "S"}],
            KeySchema=[{"AttributeName": pk_name, "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        waiter = client.get_waiter("table_exists")
        waiter.wait(TableName=table_name)
        print(f"[DynamoDB] Table ready: {table_name}")


def _ensure_sns_topic(sns, topic_name: str, alert_email: Optional[str]) -> str:
    resp = sns.create_topic(Name=topic_name)
    topic_arn = resp["TopicArn"]
    print(f"[SNS] Topic ready: {topic_arn}")
    if alert_email:
        sns.subscribe(TopicArn=topic_arn, Protocol="email", Endpoint=alert_email)
        print(f"[SNS] Subscribed {alert_email} (confirm via email inbox!)")
    return topic_arn


def _ensure_lambda_role(iam, role_name: str) -> str:
    assume_policy = json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": "lambda.amazonaws.com"},
                    "Action": "sts:AssumeRole",
                }
            ],
        }
    )
    try:
        role_arn = iam.get_role(RoleName=role_name)["Role"]["Arn"]
        print(f"[IAM] Role exists: {role_arn}")
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "NoSuchEntity":
            raise
        role_arn = iam.create_role(
            RoleName=role_name,
            AssumeRolePolicyDocument=assume_policy,
            Description="Execution role for FogRail Lambda functions",
        )["Role"]["Arn"]
        for policy_arn in [
            "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole",
            "arn:aws:iam::aws:policy/AmazonDynamoDBFullAccess",
            "arn:aws:iam::aws:policy/AmazonSNSFullAccess",
        ]:
            iam.attach_role_policy(RoleName=role_name, PolicyArn=policy_arn)
        print(f"[IAM] Created role & attached policies: {role_arn}")
        time.sleep(10)
    return role_arn


def _build_lambda_zip() -> bytes:
    buf = io.BytesIO()
    backend_dir = ROOT_DIR / "backend"
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for py_file in backend_dir.glob("*.py"):
            zf.write(py_file, arcname=f"backend/{py_file.name}")
    return buf.getvalue()


def _upsert_lambda(
    lam,
    fn_name: str,
    handler: str,
    role_arn: str,
    zip_bytes: bytes,
    env_vars: dict[str, str],
) -> str:
    try:
        lam.get_function(FunctionName=fn_name)
        resp = lam.update_function_code(FunctionName=fn_name, ZipFile=zip_bytes)
        lam.get_waiter("function_updated").wait(FunctionName=fn_name)
        lam.update_function_configuration(
            FunctionName=fn_name,
            Handler=handler,
            Runtime="python3.12",
            Timeout=30,
            MemorySize=256,
            Environment={"Variables": env_vars},
        )
        fn_arn = resp["FunctionArn"]
        print(f"[Lambda] Updated function: {fn_name}")
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        resp = lam.create_function(
            FunctionName=fn_name,
            Runtime="python3.12",
            Role=role_arn,
            Handler=handler,
            Code={"ZipFile": zip_bytes},
            Timeout=30,
            MemorySize=256,
            Environment={"Variables": env_vars},
        )
        fn_arn = resp["FunctionArn"]
        lam.get_waiter("function_active_v2").wait(FunctionName=fn_name)
        print(f"[Lambda] Created function: {fn_name}")
    return fn_arn


def deploy(region: str = "ap-south-1", alert_email: Optional[str] = None) -> dict[str, str]:
    ddb = boto3.client("dynamodb", region_name=region)
    sns = boto3.client("sns", region_name=region)
    iam = boto3.client("iam", region_name=region)
    lam = boto3.client("lambda", region_name=region)
    events = boto3.client("events", region_name=region)

    trips_table = "FogRail-ActiveTrips"
    status_table = "FogRail-TrainStatusLogs"
    backup_table = "FogRail-BackupTrains"

    _ensure_dynamodb_table(ddb, trips_table, "trip_id")
    _ensure_dynamodb_table(ddb, status_table, "train_number")
    _ensure_dynamodb_table(ddb, backup_table, "train_number")

    seed_dynamodb_tables(trips_table, status_table, backup_table, region_name=region)
    print("[DynamoDB] Seeded initial winter fog dataset.")

    topic_arn = _ensure_sns_topic(sns, "FogRail-ConnectionAlerts", alert_email)
    role_arn = _ensure_lambda_role(iam, "FogRail-LambdaRole")
    zip_bytes = _build_lambda_zip()

    env_vars = {
        "TRIPS_TABLE_NAME": trips_table,
        "TRAIN_STATUS_TABLE_NAME": status_table,
        "BACKUP_TRAINS_TABLE_NAME": backup_table,
        "ALERT_SNS_TOPIC_ARN": topic_arn,
    }

    health_arn = _upsert_lambda(
        lam,
        "FogRail-HealthCheck",
        "backend.lambda_handlers.scheduled_health_check_handler",
        role_arn,
        zip_bytes,
        env_vars,
    )
    sim_arn = _upsert_lambda(
        lam,
        "FogRail-SimulateFog",
        "backend.lambda_handlers.simulate_fog_handler",
        role_arn,
        zip_bytes,
        env_vars,
    )

    rule_name = "FogRail-5MinHealthCheck"
    rule_arn = events.put_rule(
        Name=rule_name,
        ScheduleExpression="rate(5 minutes)",
        State="ENABLED",
        Description="Periodic 5-min winter fog train connection health check",
    )["RuleArn"]
    events.put_targets(
        Rule=rule_name,
        Targets=[{"Id": "FogRailHealthCheckTarget", "Arn": health_arn}],
    )
    try:
        lam.add_permission(
            FunctionName="FogRail-HealthCheck",
            StatementId="AllowEventBridge5Min",
            Action="lambda:InvokeFunction",
            Principal="events.amazonaws.com",
            SourceArn=rule_arn,
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceConflictException":
            raise

    print(f"[EventBridge] Rule active: {rule_name} (rate(5 minutes))")
    return {
        "region": region,
        "trips_table": trips_table,
        "status_table": status_table,
        "backup_table": backup_table,
        "sns_topic_arn": topic_arn,
        "health_check_lambda": health_arn,
        "simulate_fog_lambda": sim_arn,
        "eventbridge_rule": rule_arn,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy FogRail stack to AWS via boto3")
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "ap-south-1"))
    parser.add_argument("--email", default=None, help="Optional email for SNS alerts")
    args = parser.parse_args()
    outputs = deploy(region=args.region, alert_email=args.email)
    print("\nDeployment Complete:")
    print(json.dumps(outputs, indent=2))


if __name__ == "__main__":
    main()
