# ATLAS · AWS Topology, Lineage & Analysis System

Explore AWS resources across accounts and trace their dependencies. Collectors build a graph in PostgreSQL. A FastAPI service and React interface query the saved graph, so ordinary navigation does not require a fresh AWS inventory. Collection, live diagnostics and optional actions do call AWS.

## Install locally

Use Docker with Compose v2, Python 3.12, Git and AWS CLI v2. Keep the database and web interface on a trusted workstation.

```bash
git clone https://github.com/KarimYaghi/atlas-aws.git
cd atlas-aws
python3 init-config.py
```

The initializer creates a private .env with a random database password, an API token and two different role external IDs. It refuses to overwrite the file. Retain it across restarts. Changing the password in the file alone will not rotate an existing database. Keep the optional AI and Telegram settings empty unless authorized to send account information to those services.

## Sign in to AWS

Use AWS CLI v2 and a role approved for your account. For IAM Identity Center, get your start URL or issuer URL and SSO region from your administrator. In the first command choose a session name, complete the browser prompt, select your AWS account and permission set, then choose your default workload region. The SSO region can differ from the workload region.

```bash
aws configure sso --profile operations
export AWS_PROFILE=operations
aws sso login --profile "$AWS_PROFILE"
aws sts get-caller-identity --profile "$AWS_PROFILE"
```

If you already have a working named profile, skip configuration and set AWS_PROFILE to that name. For a role profile, sign in to its source profile first. Check the returned account and ARN before proceeding. If they do not match your intended account, stop and select the right profile. Use a clean shell without exported access keys.

The CLI manages the browser login and local SSO cache. Boto3 resolves the selected profile from your AWS configuration and obtains temporary role credentials. No application password or bundled AWS keys are required. Repeat the login when your session expires. `aws sso logout` clears **all** cached IAM Identity Center sessions on the machine. See the [AWS CLI guide](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html).

## How ATLAS connects

1. Your source profile represents the operator. The API and optional scheduler mount the host AWS configuration read-only. A profile configured on an account takes precedence over the default SDK chain. Renew SSO on the host. If your host configuration uses a credential helper unavailable inside Docker, use an Identity Center profile or run the backend natively.
2. In the target account, have an administrator review [the collection role](iam/atlas-readonly-role.yaml) and deploy it with the operator account ID and the exact ATLAS_EXTERNAL_ID from your private .env. The operator also needs sts:AssumeRole for that role ARN. Check the trust policy before deployment. The external ID is a trust condition, not a substitute for credentials.
3. ATLAS calls STS AssumeRole and caches temporary credentials per account. The collection role includes optional Reachability Analyzer actions that create and delete paths and analyses and may incur charges. Omit those permissions for inventory-only environments. Leave the separate enablement role undeployed unless you explicitly intend to authorize changes.
4. The web proxy supplies the API bearer token. There is no per-user web login. Anyone who can access the local web endpoint can use its privileges. Keep the loopback bindings and do not expose this interface publicly.

## Start and collect

```bash
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8000/healthz
```

The migration container should finish successfully. Open [ATLAS](http://127.0.0.1:8080). Register an account using the interface or run the following once, substituting your target account ID and enabled regions. The profile is the **source** profile.

```bash
export TARGET_ACCOUNT_ID=123456789012
docker compose exec api atlas account add --alias sandbox \
  --account-id "$TARGET_ACCOUNT_ID" \
  --role-arn "arn:aws:iam::${TARGET_ACCOUNT_ID}:role/AtlasReadOnlyRole" \
  --profile "$AWS_PROFILE" --regions eu-west-1
docker compose exec api atlas collect sandbox
```

Review the collection report for missing services before relying on the graph. For AssumeRole errors check source identity, target ARN, trust conditions and external ID. For profile errors check that the container user can read the mounted AWS configuration and cached SSO session. Avoid sharing logs with account details.

Stop with `docker compose down` to retain the database volume. The optional scheduler and enablement features are described below. For development use `uv sync` and `uv run pytest`. The web application uses `npm ci` and `npm run build` from web/.

## API surface (Phase 1)

```
POST   /api/v1/accounts                        register account
GET    /api/v1/accounts                        list + last-collection status
DELETE /api/v1/accounts/{alias}
POST   /api/v1/accounts/{alias}/collect        async collection → {run_id}; 409 if running
GET    /api/v1/runs/{run_id}                   status + stats + errors
GET    /api/v1/accounts/{alias}/resources      filters: service, type, region, state, tag=K:V, q
GET    /api/v1/accounts/{alias}/resources/{node_id}   NodeDetail (node_id may be an ARN)
GET    /api/v1/accounts/{alias}/graph          ?services=ec2,vpc → GraphPayload
GET    /api/v1/accounts/{alias}/summary        counts by service/type/region
GET    /healthz
```

## Collection coverage

36 collectors map the account (`src/atlas/collectors/`):

- **Core network/compute:** ec2, vpc, security groups, autoscaling, elbv2, lambda, s3
- **Compute/containers:** eks, ecs, ecr, elasticbeanstalk, apprunner
- **Data:** rds, dynamodb, elasticache, redshift, opensearch, efs
- **Messaging:** sqs, sns, kinesis, msk
- **Edge/DNS:** cloudfront, route53, apigateway, wafv2, globalaccelerator, classic elb
- **Identity/org:** iam (roles, users, groups, managed+inline policies), organizations
- **Security/ops:** kms, secretsmanager, cloudwatch, config, guardduty/config/cloudtrail/…
  service-status, bedrock

Cross-service relationships are typed edges (`IN_SUBNET`, `SECURED_BY`,
`USES_ROLE`, `MOUNTS`, `ENCRYPTED_BY`, `CONTAINS`, …). A post-collection pass
(`analysis/policy_access.py`) reads each IAM principal's Allow resource patterns
and emits **`CAN_ACCESS`** edges — "which user/role can reach which server /
bucket / table" — surfaced as an identity lane in the topology. It is coarse
attribute matching (no conditions / permission boundaries / SCP denies), not a
full IAM evaluator, and labels itself as such. The `AtlasReadOnlyRole` inline
policy (`iam/atlas-readonly-role.json` / `.yaml`) grants read-only access for
every collector; regions and services not in use simply soft-fail (the run is
`partial`, never aborted).

**Try it without AWS:** `atlas seed-demo` builds a synthetic "megacorp" account
— 4 VPCs across two regions joined by a Transit Gateway, EC2/EKS/RDS/EFS in-VPC,
regional S3/DynamoDB/Bedrock, and IAM principals wired to what they can access —
straight into the database, so every view can be exercised against a complex
environment at zero cost.

## Web UI (Phase 2)

A Vite + React + TypeScript app in `web/` — the account switcher, inventory
drill-down, resource detail drawer, and collection trigger. All view state
(active account, filters, open drawer) lives in the URL, so any screen is a
shareable deep link.

In the packaged stack it is built into the `atlas-web` nginx image and served
at `http://localhost:8080`. For frontend work use dev mode — Postgres and the
API in Docker, Vite native on the host for full-speed HMR:

```bash
make dev               # http://localhost:5173  (Node 20+ required)
```

Dev and prod are both same-origin: the app calls a relative `/api/v1`, and the
bearer token is injected server-side (nginx in prod, the Vite dev proxy in
dev, both reading the root `.env`). There is no `web/.env.local`, no CORS
config, and the token never enters the browser bundle. **Dev and prod differ
only in who serves the JavaScript.** `npm run ci` runs ESLint, the token-only
color lint, and a type-checked production build.

## AWS Architecture Icons

The web UI renders official AWS Architecture Icons (Design V2 spec Section 3).
Source: <https://aws.amazon.com/architecture/icons/>, **release 04302026
(Q2 2026)**, curated subset in `web/src/assets/aws-icons/` — Service icons
(filled squares) on topology nodes, Resource icons (line-art) in tables,
drawers, chips, and the rail; icons are unmodified per AWS usage terms. To
upgrade: download the current package, re-copy the mapped files, update the
release number here.

## Architecture

```
src/atlas/
├── config.py          Pydantic Settings (env prefix ATLAS_)
├── logging.py         structlog JSON logging
├── core/
│   ├── schema.py      Node / Edge / RelationType + canonical ID builders
│   ├── graph.py       GraphStore: queries, NodeDetail, NetworkX export
│   └── registry.py    account registry CRUD
├── aws/
│   ├── sessions.py    SessionFactory (AssumeRole + ExternalId + cache)
│   └── errors.py      error taxonomy
├── collectors/        one file per service; base.py = contract + runner
├── analysis/          reachability engine (Phase 3 stub)
├── api/               FastAPI /api/v1
└── cli.py             Typer CLI
```

Every collection run is a full immutable snapshot (`collection_id`); the
"current graph" is the latest successful run per account. Dangling edges
(targets outside scanned scope) are kept and flagged `properties.dangling`.

## IAM deployment by a target administrator

Use the CloudFormation console in the target account. Choose Create stack, upload [the collection template](iam/atlas-readonly-role.yaml), and enter the **operator** account ID as OpsAccountId. Supply the read external ID generated by init-config.py. Review each action and the named IAM capabilities before deploying. Use the resulting role ARN when registering the account. The collection role requires no persistent key.

Optional changes require a separate [enablement template](iam/atlas-enablement-role.yaml) with ATLAS_ENABLEMENT_EXTERNAL_ID. Use it only after a separate permissions review. Register its ARN as enablement_role_arn. To remove write access unregister that ARN and delete the enablement stack.

## Scheduled collection + digest (Phase 7, optional)

A `scheduler` compose service exists behind a profile, **off by default**:

```bash
docker compose --profile scheduler up -d
```

It runs `atlas schedule`: a plain loop that collects every enabled account
every `ATLAS_COLLECT_INTERVAL_HOURS` (default 12) and sends the Telegram
digest at `ATLAS_DIGEST_HOUR` (set `ATLAS_TELEGRAM_BOT_TOKEN` +
`ATLAS_TELEGRAM_CHAT_ID`). A Postgres advisory lock prevents double-collection.
No APScheduler, no Celery, no Redis. There is deliberately **no scheduler
inside the API process**.

**Be honest about what this is worth on a laptop:** a machine that is closed
at night does not run nightly jobs. The loop fires opportunistically while the
lid is open and misses otherwise — fine for keeping the graph warm during a
work day, useless as an alerting mechanism. Do not rely on it for anything
time-critical. It exists because it is ten lines and because it is the exact
component that becomes real when ATLAS is deployed off-laptop
(EventBridge Scheduler → Fargate, database reachable from the task). The enablement role is structurally enable-only:
no Delete/Disable/Stop/Remove/Update action for any service, plus an explicit
NeverDestroy deny. Note one deliberate deviation from the Phase 5 spec draft:
its `iam:*Role*` deny also matched `iam:CreateServiceLinkedRole` (explicit
deny beats allow), which would have broken Config/GuardDuty enablement — the
templates list the destructive role actions explicitly instead.
