"""Seed (or rotate) the staging access-gate credentials.

The staging distribution's viewer-request functions read two keys from a
CloudFront KeyValueStore (app/infrastructure/lib/edge/staging-gate.ts):

    basic_credentials   base64("specodex:<password>")   browser login
    cookie_token        random token                    gate cookie value

The store is created empty by CDK and the gate fails closed until this
script has run once. Idempotent: without --rotate it reuses the values
already in SSM, so re-running only re-syncs the store and the CI secret.

Where the values live (never printed, never in git or a template):
    SSM SecureString /datasheetminer/staging/gate-login   "specodex:<password>"
    SSM SecureString /datasheetminer/staging/gate-token   cookie token
    GitHub Actions secret STAGING_GATE_TOKEN              cookie token (smoke tests)

Read the login back with:
    aws ssm get-parameter --name /datasheetminer/staging/gate-login \\
        --with-decryption --query Parameter.Value --output text

Usage (the KVS data-plane API signs with SigV4A, which botocore only does
with the CRT extra; pulled in per run, not a project dependency):
    uv run --with "botocore[crt]" python scripts/staging_gate_seed.py            # seed / re-sync
    uv run --with "botocore[crt]" python scripts/staging_gate_seed.py --rotate   # new password + token
"""

from __future__ import annotations

import argparse
import base64
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request

import boto3

REGION = "us-east-1"
STACK = "DatasheetMiner-Staging-Frontend"
SSM_LOGIN = "/datasheetminer/staging/gate-login"
SSM_TOKEN = "/datasheetminer/staging/gate-token"
GH_REPO = "JimothyJohn/specodex"
GH_SECRET = "STAGING_GATE_TOKEN"
USER = "specodex"
COOKIE = "specodex_gate"


def stack_output(cfn, key: str) -> str | None:
    stack = cfn.describe_stacks(StackName=STACK)["Stacks"][0]
    for out in stack.get("Outputs", []):
        if out["OutputKey"] == key:
            return out["OutputValue"]
    return None


def ssm_get(ssm, name: str) -> str | None:
    try:
        return ssm.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        return None


def status(url: str, cookie: str | None = None) -> int:
    req = urllib.request.Request(url)
    if cookie:
        req.add_header("Cookie", f"{COOKIE}={cookie}")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--rotate", action="store_true", help="generate a new password and token"
    )
    args = ap.parse_args()

    cfn = boto3.client("cloudformation", region_name=REGION)
    ssm = boto3.client("ssm", region_name=REGION)
    kvs = boto3.client("cloudfront-keyvaluestore", region_name=REGION)

    kvs_arn = stack_output(cfn, "GateStoreArn")
    if not kvs_arn:
        print(
            f"{STACK} has no GateStoreArn output: deploy the gated staging stack first."
        )
        return 1
    site_url = stack_output(cfn, "SiteUrl") or stack_output(cfn, "CloudFrontUrl")
    if not site_url:
        print(f"{STACK} has neither a SiteUrl nor a CloudFrontUrl output.")
        return 1

    login = None if args.rotate else ssm_get(ssm, SSM_LOGIN)
    token = None if args.rotate else ssm_get(ssm, SSM_TOKEN)
    if not login:
        login = f"{USER}:{secrets.token_urlsafe(18)}"
        ssm.put_parameter(
            Name=SSM_LOGIN, Value=login, Type="SecureString", Overwrite=True
        )
        print(f"wrote new login to SSM {SSM_LOGIN}")
    if not token:
        token = secrets.token_urlsafe(36)
        ssm.put_parameter(
            Name=SSM_TOKEN, Value=token, Type="SecureString", Overwrite=True
        )
        print(f"wrote new cookie token to SSM {SSM_TOKEN}")

    etag = kvs.describe_key_value_store(KvsARN=kvs_arn)["ETag"]
    kvs.update_keys(
        KvsARN=kvs_arn,
        IfMatch=etag,
        Puts=[
            {
                "Key": "basic_credentials",
                "Value": base64.b64encode(login.encode()).decode(),
            },
            {"Key": "cookie_token", "Value": token},
        ],
    )
    print(f"updated KeyValueStore {kvs_arn.rsplit('/', 1)[-1]}")

    gh = subprocess.run(
        ["gh", "secret", "set", GH_SECRET, "--repo", GH_REPO],
        input=token,
        text=True,
        capture_output=True,
    )
    if gh.returncode != 0:
        print(f"could not set GitHub secret {GH_SECRET}: {gh.stderr.strip()}")
        return 1
    print(f"set GitHub Actions secret {GH_SECRET}")

    # KVS writes took ~85 s to reach the function runtime in a 2026-12-13
    # test; poll for up to 4 minutes before judging.
    health = f"{site_url}/health"
    for _ in range(80):
        open_code, gated_code = status(health), status(health, token)
        if open_code == 401 and gated_code == 200:
            break
        time.sleep(3)
    print(f"{health}: without cookie {open_code}, with cookie {gated_code}")
    if (open_code, gated_code) != (401, 200):
        print("gate did not converge to 401 / 200")
        return 1
    print("gate OK. Browser login: user 'specodex', password in SSM " + SSM_LOGIN)
    return 0


if __name__ == "__main__":
    sys.exit(main())
