"""Cleanly tear down all FogRail AWS resources provisioned by deploy_aws.py."""
from __future__ import annotations

import argparse
import os

import boto3
from botocore.exceptions import ClientError


def teardown(region: str = "ap-south-1") -> None:
    events = boto3.client("events", region_name=region)
    lam = boto3.client("lambda", region_name=region)
    ddb = boto3.client("dynamodb", region_name=region)
    sns = boto3.client("sns", region_name=region)

    rule_name = "FogRail-5MinHealthCheck"
    try:
        events.remove_targets(Rule=rule_name, Ids=["FogRailHealthCheckTarget"])
        events.delete_rule(Name=rule_name)
        print(f"[EventBridge] Deleted rule: {rule_name}")
    except ClientError:
        pass

    for fn in ["FogRail-HealthCheck", "FogRail-SimulateFog"]:
        try:
            lam.delete_function(FunctionName=fn)
            print(f"[Lambda] Deleted function: {fn}")
        except ClientError:
            pass

    for tbl in ["FogRail-ActiveTrips", "FogRail-TrainStatusLogs", "FogRail-BackupTrains"]:
        try:
            ddb.delete_table(TableName=tbl)
            print(f"[DynamoDB] Deleting table: {tbl}")
        except ClientError:
            pass

    for topic in sns.list_topics().get("Topics", []):
        if topic["TopicArn"].endswith(":FogRail-ConnectionAlerts"):
            sns.delete_topic(TopicArn=topic["TopicArn"])
            print(f"[SNS] Deleted topic: {topic['TopicArn']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Teardown FogRail AWS resources")
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "ap-south-1"))
    args = parser.parse_args()
    teardown(region=args.region)
