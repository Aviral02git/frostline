"""Put FrostLine on AWS, inside the free tier.

Creates, idempotently:
  DynamoDB table        one on-demand table for state, alerts and approvals
  SNS topic             carries the warning (no subscriber until you add one)
  Lambda  nightly       the decision, fired by EventBridge at 18:00 IST
  Lambda  api           the dashboard's only endpoint, GET /tonight
  Lambda  subscribe     the page's email form, which subscribes an address to SNS
  Function URL          public POST endpoint for that form
  HTTP API              routes /tonight to that Lambda
  EventBridge rule      cron(30 12 * * ? *) = 18:00 Asia/Kolkata
  S3 bucket             the dashboard, served as a static website

Nothing here bills by the hour: no EC2, no NAT, no RDS. Every resource is
inside the always-free allowance at this size. Run with --dry-run to see the
plan without creating anything.

    python3 deploy.py --dry-run
    python3 deploy.py

Credentials come from the usual AWS environment (AWS_ACCESS_KEY_ID,
AWS_SECRET_ACCESS_KEY, AWS_SESSION_TOKEN) or ~/.aws/credentials.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import zipfile

import boto3
from botocore.exceptions import ClientError

REGION = os.environ.get("FROSTLINE_REGION", "ap-south-1")
TABLE = "frostline-state"
TOPIC = "frostline-alerts"
NIGHTLY = "frostline-nightly"
API_FN = "frostline-api"
SUBSCRIBE_FN = "frostline-subscribe"
RULE = "frostline-evening"
SCHEDULE = "cron(30 12 * * ? *)"   # 18:00 Asia/Kolkata
ROOT = os.path.dirname(os.path.abspath(__file__))


def build_zip(path: str = "build/lambda.zip") -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for folder, _, files in os.walk(os.path.join(ROOT, "frostline")):
            for name in files:
                if not name.endswith(".py"):
                    continue
                full = os.path.join(folder, name)
                z.write(full, os.path.relpath(full, ROOT))
        z.write(os.path.join(ROOT, "model.json"), "model.json")
        for name in ("replay_night.json", "districts.json"):
            extra = os.path.join(ROOT, "data", name)
            if os.path.exists(extra):
                z.write(extra, f"data/{name}")
    return path


def ensure_table(ddb, dry: bool):
    try:
        ddb.describe_table(TableName=TABLE)
        print(f"  dynamodb  {TABLE} exists")
        return
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
    if dry:
        print(f"  dynamodb  would create {TABLE}")
        return
    ddb.create_table(TableName=TABLE, BillingMode="PAY_PER_REQUEST",
                     AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
                     KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}])
    ddb.get_waiter("table_exists").wait(TableName=TABLE)
    print(f"  dynamodb  created {TABLE}")


def ensure_topic(sns, dry: bool) -> str | None:
    if dry:
        print(f"  sns       would create {TOPIC}")
        return None
    arn = sns.create_topic(Name=TOPIC)["TopicArn"]
    print(f"  sns       {arn}")
    return arn


def ensure_lambda(lam, name: str, handler: str, zip_path: str, env: dict, dry: bool) -> str | None:
    code = {"ZipFile": open(zip_path, "rb").read()}
    try:
        lam.get_function(FunctionName=name)
        exists = True
    except ClientError:
        exists = False
    if dry:
        print(f"  lambda    would {'update' if exists else 'create'} {name} ({handler})")
        return None
    if exists:
        lam.update_function_code(FunctionName=name, ZipFile=code["ZipFile"])
        lam.get_waiter("function_updated").wait(FunctionName=name)
        lam.update_function_configuration(FunctionName=name, Handler=handler,
                                          Environment={"Variables": env}, Timeout=60, MemorySize=256)
        print(f"  lambda    updated {name}")
    else:
        lam.create_function(FunctionName=name, Runtime="python3.12", Role=role_arn(lam),
                            Handler=handler, Code=code, Environment={"Variables": env},
                            Timeout=60, MemorySize=256, Publish=True)
        lam.get_waiter("function_active").wait(FunctionName=name)
        print(f"  lambda    created {name}")
    return lam.get_function(FunctionName=name)["Configuration"]["FunctionArn"]


ROLE = "frostline-lambda"


def role_arn(lam=None) -> str:
    """An execution role for the two functions, created once if it is missing."""
    if os.environ.get("FROSTLINE_ROLE_ARN"):
        return os.environ["FROSTLINE_ROLE_ARN"]
    iam = boto3.client("iam")
    try:
        return iam.get_role(RoleName=ROLE)["Role"]["Arn"]
    except ClientError:
        pass
    trust = {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"},
        "Action": "sts:AssumeRole"}]}
    arn = iam.create_role(RoleName=ROLE, AssumeRolePolicyDocument=json.dumps(trust),
                          Description="FrostLine nightly and api functions")["Role"]["Arn"]
    iam.attach_role_policy(RoleName=ROLE,
                           PolicyArn="arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole")
    iam.put_role_policy(RoleName=ROLE, PolicyName="frostline-data", PolicyDocument=json.dumps({
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Scan"],
             "Resource": f"arn:aws:dynamodb:{REGION}:{account_id()}:table/{TABLE}"},
            {"Effect": "Allow", "Action": "sns:Publish", "Resource": "*"},
            {"Effect": "Allow", "Action": "sns:Subscribe", "Resource": "*"},
        ],
    }))
    print(f"  iam       created role {ROLE}")
    time.sleep(10)  # IAM is eventually consistent; Lambda will not accept it immediately
    return arn


def ensure_api(apigw, lam, fn_arn: str, dry: bool) -> str | None:
    apis = apigw.get_apis(Items=[])["Items"] if False else apigw.get_apis().get("Items", [])
    api = next((a for a in apis if a["Name"] == "frostline"), None)
    if dry:
        print("  apigw     would create HTTP API frostline with GET /tonight")
        return None
    if not api:
        api = apigw.create_api(Name="frostline", ProtocolType="HTTP",
                               CorsConfiguration={"AllowOrigins": ["*"], "AllowMethods": ["GET"]})
        print(f"  apigw     created {api['ApiId']}")
    api_id = api["ApiId"]
    integs = apigw.get_integrations(ApiId=api_id)["Items"]
    integ = next((i for i in integs if i["IntegrationUri"] == fn_arn), None)
    if not integ:
        integ = apigw.create_integration(ApiId=api_id, IntegrationType="AWS_PROXY",
                                         IntegrationUri=fn_arn, PayloadFormatVersion="2.0")
    try:
        apigw.create_route(ApiId=api_id, RouteKey="GET /tonight",
                           Target=f"integrations/{integ['IntegrationId']}")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConflictException":
            raise
    try:
        apigw.create_stage(ApiId=api_id, StageName="$default", AutoDeploy=True)
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConflictException":
            raise
    try:
        lam.add_permission(FunctionName=API_FN, StatementId="apigw-invoke",
                           Action="lambda:InvokeFunction", Principal="apigateway.amazonaws.com",
                           SourceArn=f"arn:aws:execute-api:{REGION}:{account_id()}:{api_id}/*")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceConflictException":
            raise
    url = f"https://{api_id}.execute-api.{REGION}.amazonaws.com/tonight"
    print(f"  apigw     {url}")
    return url


def ensure_function_url(lam, name: str, dry: bool) -> str | None:
    """A public URL for a function, with the two permissions it needs."""
    if dry:
        print(f"  lambda    would create a function URL for {name}")
        return None
    try:
        url = lam.get_function_url_config(FunctionName=name)["FunctionUrl"]
    except ClientError:
        cfg = lam.create_function_url_config(
            FunctionName=name, AuthType="NONE",
            Cors={"AllowOrigins": ["*"], "AllowMethods": ["POST"],
                  "AllowHeaders": ["content-type"], "MaxAge": 3600})
        url = cfg["FunctionUrl"]
    for sid, action, extra in (("url-invoke", "lambda:InvokeFunctionUrl",
                                {"FunctionUrlAuthType": "NONE"}),
                               ("url-invoke-function", "lambda:InvokeFunction", {})):
        try:
            lam.add_permission(FunctionName=name, StatementId=sid, Action=action,
                               Principal="*", **extra)
        except ClientError as e:
            if e.response["Error"]["Code"] != "ResourceConflictException":
                raise
    print(f"  lambda    url {url}")
    return url


def account_id() -> str:
    return boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]


def ensure_rule(events, lam, fn_arn: str, dry: bool):
    if dry:
        print(f"  events    would create {RULE} {SCHEDULE}")
        return
    try:
        events.put_rule(Name=RULE, ScheduleExpression=SCHEDULE, State="ENABLED",
                        Description="FrostLine evening run, 18:00 IST")
    except ClientError as e:
        raise SystemExit(f"could not create the schedule: {e}")
    try:
        lam.add_permission(FunctionName=NIGHTLY, StatementId="events-invoke",
                           Action="lambda:InvokeFunction", Principal="events.amazonaws.com",
                           SourceArn=f"arn:aws:events:{REGION}:{account_id()}:rule/{RULE}")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceConflictException":
            raise
    events.put_targets(Rule=RULE, Targets=[{"Id": "nightly", "Arn": fn_arn}])
    print(f"  events    {RULE} -> {NIGHTLY}")


def ensure_site(s3, api_url: str | None, subscribe_url: str | None, dry: bool) -> str | None:
    bucket = f"frostline-{account_id()}-{REGION}"
    if dry:
        print(f"  s3        would create {bucket} and upload the dashboard")
        return None
    try:
        s3.head_bucket(Bucket=bucket)
    except ClientError:
        kwargs = {"Bucket": bucket}
        if REGION != "us-east-1":
            kwargs["CreateBucketConfiguration"] = {"LocationConstraint": REGION}
        s3.create_bucket(**kwargs)
        s3.delete_public_access_block(Bucket=bucket)
        policy = {
            "Version": "2012-10-17",
            "Statement": [{
                "Sid": "PublicRead", "Effect": "Allow", "Principal": "*",
                "Action": "s3:GetObject", "Resource": f"arn:aws:s3:::{bucket}/*",
            }],
        }
        s3.put_bucket_policy(Bucket=bucket, Policy=json.dumps(policy))
        s3.put_bucket_website(Bucket=bucket, WebsiteConfiguration={
            "IndexDocument": {"Suffix": "index.html"},
            "ErrorDocument": {"Key": "index.html"},
        })
        print(f"  s3        created {bucket}")
    with open(os.path.join(ROOT, "web", "index.html"), "rb") as f:
        s3.put_object(Bucket=bucket, Key="index.html", Body=f.read(),
                      ContentType="text/html; charset=utf-8")
    if api_url or subscribe_url:
        cfg = {}
        if api_url:
            cfg["apiUrl"] = api_url
        if subscribe_url:
            cfg["subscribeUrl"] = subscribe_url
        s3.put_object(Bucket=bucket, Key="config.json",
                      Body=json.dumps(cfg).encode(),
                      ContentType="application/json")
    url = f"http://{bucket}.s3-website.{REGION}.amazonaws.com"
    print(f"  s3        {url}")
    return url


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    dry = args.dry_run

    print(f"FrostLine deploy to {REGION}{' (dry run)' if dry else ''}")
    if dry and boto3.Session().get_credentials() is None:
        print("  no credentials found, so this is the plan only:")
        for line in (
            f"  dynamodb  create {TABLE} (on demand, id as key)",
            f"  sns       create {TOPIC}",
            f"  iam       create or reuse role {ROLE} (basic execution + table + publish)",
            f"  lambda    create {NIGHTLY} (frostline.aws.handlers.nightly)",
            f"  lambda    create {API_FN} (frostline.aws.handlers.api)",
            f"  lambda    create {SUBSCRIBE_FN} (frostline.aws.handlers.subscribe) + public function URL",
            f"  apigw     create HTTP API, GET /tonight",
            f"  events    create {RULE} {SCHEDULE}",
            f"  s3        create frostline-<account>-{REGION} and upload the dashboard",
        ):
            print(line)
        return 0
    session_kwargs = {"region_name": REGION}
    ddb = boto3.client("dynamodb", **session_kwargs)
    sns = boto3.client("sns", **session_kwargs)
    lam = boto3.client("lambda", **session_kwargs)
    apigw = boto3.client("apigatewayv2", **session_kwargs)
    events = boto3.client("events", **session_kwargs)
    s3 = boto3.client("s3", **session_kwargs)

    if not dry:
        print(f"  account   {account_id()}")
    zip_path = build_zip()
    print(f"  package   {zip_path} ({os.path.getsize(zip_path)//1024} KB)")

    ensure_table(ddb, dry)
    topic = ensure_topic(sns, dry)
    nightly_env = {"FROST_TABLE": TABLE, "MODEL_PATH": "model.json"}
    if topic:
        nightly_env["ALERT_TOPIC_ARN"] = topic
    nightly_arn = ensure_lambda(lam, NIGHTLY, "frostline.aws.handlers.nightly", zip_path, nightly_env, dry)
    api_arn = ensure_lambda(lam, API_FN, "frostline.aws.handlers.api", zip_path,
                            {"FROST_TABLE": TABLE}, dry)
    api_url = ensure_api(apigw, lam, api_arn, dry) if api_arn else None
    sub_arn = ensure_lambda(lam, SUBSCRIBE_FN, "frostline.aws.handlers.subscribe", zip_path,
                            {"ALERT_TOPIC_ARN": topic} if topic else {}, dry)
    sub_url = ensure_function_url(lam, SUBSCRIBE_FN, dry) if sub_arn else None
    if nightly_arn:
        ensure_rule(events, lam, nightly_arn, dry)
    site = ensure_site(s3, api_url, sub_url, dry)

    print("\nDone.")
    if site:
        print(f"  dashboard: {site}")
    if api_url:
        print(f"  data:      {api_url}")
    if sub_url:
        print(f"  subscribe: {sub_url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
