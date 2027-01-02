---
title: Platform Security
icon: lucide/shield-check
---

# Platform security

See [Security by deployment target](#security-by-deployment-target) for the controls on Docker Compose and Kubernetes.
See [Building SRDP](#building-srdp) for the checks applied to source code and release images.

SRDP follows three security principles.
Every container gets the least privilege it needs.
Every setting is secure by default.
Everything SRDP builds can be traced to its source.

## Building SRDP

### Development

- Pre-commit hooks run before each commit.
  They look for secrets and private keys and check code style, types and YAML.
  They also look for IPv4 addresses, home paths, email addresses and cloud account numbers in the docs.
- `just test` runs the tests that keep Docker Compose, the Helm chart and `srdp.toml` consistent.
- Contributors and AI assistants follow a review checklist for injection, least privilege, state consistency and failure order.

### Pull Request Gates

- CI runs the same hooks on all files, so skipping them locally does not get a change through.
- A change reaches `main` only through a pull request with green checks.
- This demo requires no approval, because the agent merges its own pull requests.
  [Issue #178](https://github.com/ceferonl/polder/issues/178) brings back the approval for production.
- Direct pushes, force pushes and deletion of `main` are blocked for everyone.

### Dependencies and Updates

Dependencies are frozen.
A build contains exactly what was reviewed.

- `uv.lock` holds a hash for every Python package file.
  A package that differs from the locked one stops the build.
- Every Python image installs exactly the versions in `uv.lock`.
  The build fails when the lock file is out of date.
- Base images, `uv` and third-party images are pinned by digest, a hash of the exact image.
- GitHub Actions and pre-commit hooks are pinned by commit SHA.
- Tests fail on a base or third-party image without a digest and on an Action or hook without a commit SHA.
- Renovate is off in this demo, and there is no Dependabot configuration for version updates.
  A new version therefore needs a pull request by hand.

### Container Images

The runtime stage of every image is a Docker Hardened Image.
An attacker finds little to use in it.

- The example project images follow the same pattern as the platform images.
- Dagster sends no usage data.

### Code and Image Scanning

- Trivy scans the images of this demo during a release, and a critical finding with a fix stops the release.
- The workflows of SRDP that scan the images on a pull request and every day are off in this demo.
  [Issue #731](https://github.com/ceferonl/polder/issues/731) adds a scheduled scan.
- CI checks the dependencies that a pull request changes for known vulnerabilities.
- Dependabot alerts on vulnerable Python packages.
- GitHub scans every push for secrets and blocks known credential formats.
- Each accepted risk sits in `.trivyignore` with a reason and an expiry date.

### Release Evidence

Every published platform image comes with evidence of where it came from and what it contains.
This evidence consists of build attestations, which are signed statements about an image.

- The signature shows that the image came from the SRDP build workflow and that nobody changed it afterwards.
- The build provenance records the commit, the workflow and the time of the build.
- The SBOM, a list of every package inside the image, ships with the image.
- Images are pushed by digest.
  Version tags are set last, so a tag never points at an image that failed a check.

### Verify It Yourself

- Check the signature and the build provenance as [Cloud Deployment](06-deployment.md#verifying-published-images) describes.
- Read the SBOM with `docker buildx imagetools inspect ghcr.io/srdp-hub/<image>:<version> --format '{{ json .SBOM }}'`.

## Running SRDP

### Security by deployment target

[ADR-0018](adr/0018-deployment-target-support.md) describes the proposed support policy for both targets.
Compose and Kubernetes should enforce the same application access rules.
The table distinguishes settings present in the deployment files from proposed requirements.
A manifest setting alone does not demonstrate enforcement on a running host or cluster.

| Control | Docker Compose today | Kubernetes today | Required outcome |
|:---|:---|:---|:---|
| Sign-in and TLS | Traefik and OAuth2-Proxy protect app routes, but base proxy flags skip issuer verification and TLS certificate verification for the OIDC provider. | The base chart also sets both proxy verification skips. | Verify the issuer and certificate on both targets, including with a trusted development CA. |
| First administrator | The base configuration requires the first password change of the admin, and local development waives it. | The base chart and the production example require the first password change, and `values-local.yaml` waives it. | Require the first password change on both targets. |
| Self-registration | Compose creates the instance with self-registration off. | The chart creates the instance with self-registration off. | Nobody registers through the login page, on both targets. An external IdP with creation allowed still adds its own users, as [Who Can Sign In](#who-can-sign-in) describes. The recipes `just demo-accounts` (Compose), `just azure-up` and `just padc-oidc <env>` can add the Entra IdP, and the chart alone adds none. |
| Secrets and database access | Local credentials come from `.env` and setup provisions database roles. | Consumers reference named Secrets, with distinct DuckLake reader and writer credentials. The code of path C gives each service its own S3 key, as [Pad C: one S3 key per service](06-deployment.md#pad-c-one-s3-key-per-service) describes. | Give each workload only its own credentials and verify denied writes to both catalog and data files. |
| Container permissions | Services use capability drops and privilege restrictions. | Chart helpers and component values set security contexts, including read-only root filesystems and seccomp profiles for selected workloads. | Check effective permissions on every service and run, including writable mounts. |
| Workload identity | Host and Docker administration remain trusted capabilities. | The setup Job disables automatic ServiceAccount token mounting, and other components have their own settings. | Limit API access to the Kubernetes workloads that need it and verify their effective RBAC grants. |
| Network isolation | Published ports and Compose networks define reachable services on one host. | The chart refuses every incoming connection to a pod, and opens each service for its clients, as [Connections between services](#connections-between-services) describes. | The operator supplies an enforcing network plugin and the policies for the traffic to external services, as [ADR-0013](adr/0013-platform-state-and-network-needs.md) decides. Verify a denied connection. |
| Admission controls | Compose has no cluster admission controller. | Pod security settings describe requested permissions, and cluster admission policy is a separate operator control. | Require compatible workload manifests and demonstrate that production admission rejects an out-of-policy pod. |

Kubernetes adds independent enforcement through workload identity, network policy and admission control.
Those protections depend on cluster configuration and do not follow from installing the chart alone.

### Connections between services

The chart makes the NetworkPolicies in `deploy/kubernetes/srdp-chart/templates/networkpolicies.yaml`, and they are on by default.
The policy `srdp-default-deny-ingress` refuses every incoming connection to a pod in the namespace.
Each policy `srdp-allow-<service>` opens one service for its clients.

| Service | Clients in the chart |
|:---|:---|
| Traefik | every client, on HTTP and HTTPS |
| OAuth2-Proxy, the API, the hub and every app | Traefik |
| Zitadel | Traefik, its login page and Prometheus |
| The read-only Dagster webserver | Traefik, and the API when `api.dagsterReadOnlyWebserver` is on |
| The read-write Dagster webserver | the API, and the code locations when `networkPolicies.codeLocationsToDagster` is on |
| A code location | the webservers and the daemon of Dagster |
| Marquez | its web page, the code locations and the run pods |
| PostgreSQL, Garage and Lakekeeper | only the pods with a role, a key or an account there |
| Valkey | OAuth2-Proxy |
| Prometheus and Loki | Grafana, and Alloy for Loki |

`values-hr.yaml` turns on `networkPolicies.codeLocationsToDagster`, because the HR checks start runs through the GraphQL API.
`values-padc.yaml` turns it off again, so on OVHcloud only the private Traefik reaches the read-write webserver.
A cloud without a private Traefik loads that layer too, and turns the value on again in its own values.

- The policies need a network plugin that enforces them.
  Without one, Kubernetes accepts the policies and blocks nothing.
- The first policy selects every pod in the namespace, so a pod that you add yourself needs a policy of its own for its clients.
- A policy in your own deployment can only open more, because policies add up.
- The policies do not limit outgoing traffic.

Compose has no such policies.
Its networks separate the database, the login, the sessions, the container socket and the integration services from the rest, as [Networks](04-architecture.md#networks) lists.
Containers on the same network reach each other on every port.
Compose runs on one host, and a network for each pair of services would add a name and a place to break for each connection.
For a stricter separation, use Kubernetes.

### Who Can Sign In

The SRDP app routes sit behind Traefik with an OAuth2-Proxy forwardAuth, which needs a sign-in through Zitadel.
OAuth2-Proxy accepts every e-mail domain (`--email-domain=*`) and checks no project role.
Every app therefore also asks for a role, and a user without a role opens only the hub.
Marimo, Quarto, OpenMetadata, the developer portal and the base dashboard ask for `platform-user`, the base role of every colleague.
The HR dashboard asks for `hr-reader`.
Dagster, the SQL console, Marquez and Grafana ask for `platform-admin`, and that role opens every other app too.
The role `hr-reader` alone does not open an app that asks for the base role.
Traefik asks the API for that check at `GET /authorize`, after the sign-in.
Traefik refuses the request when the API does not answer.
The API also asks for a role before it returns the columns, the row count or the rows of a table.
A table without a rule needs `platform-admin`.
The names of tables and the runs and assets of Dagster need `platform-user`.
The hub asks only for the sign-in, because it shows only links.
SQL in the console reaches only the lake: its data files, its catalog and, with Iceberg, the token endpoint (`src/srdp/duckdb_ui/server.py`).
Two routes of the platform skip the forwardAuth.
The route of the Gravitee gateway runs no forwardAuth (`config/traefik/dynamic/gateway.yml`), because the gateway checks the token itself.
The OEAPI paths `/persons` and `/organisations` of the OEAPI run no forwardAuth, on Compose and on Kubernetes.
The API checks the token and the `hr-reader` role itself on every OEAPI route (`src/srdp/oeapi/auth.py`).
The app names that role in `projects/oeapi/src/api/app.py`.
A machine with a service account can therefore call these paths without a browser sign-in.
Compose routes them in `config/traefik/dynamic/oeapi.yml`.
The chart routes them in the Ingress `api-oeapi-ingress`, which exists only with `api.oeapi.enabled`.
All other API paths keep the forwardAuth.
OAuth2-Proxy also accepts a Zitadel token in the `Authorization` header, so that a user can call the API outside a browser.
The same role check applies to that token.
Traefik removes that header on the hub, Marimo, Quarto and the base dashboard, so these pages open only with a browser session.
[Toegang](architecture/access.md#rollen) lists the role of each app and each API path.
A token for another audience gives 401 on every path with a role check, and a token without the role gives 403.

For an account with a password, the login page shows the same page and message as for an unknown user name.
Someone without a Zitadel account who signs in through Entra for the first time selects *Microsoft* on the login page, because a typed name leads to the password step.
A session of OAuth2-Proxy lasts 12 hours, as long as the access token in it.
The cookie of the browser holds only a reference to the session, and the session itself is in Valkey.
The button *Uitloggen* on the start page opens `/oauth2/sign_out`.
OAuth2-Proxy then deletes the session in Valkey, so a copy of the cookie stops working.
It also ends the session at Zitadel, so the next visit asks for a sign-in again.
The session at Zitadel stays when Zitadel does not answer, as [Sign-out does not end the session](07-troubleshooting.md#sign-out-does-not-end-the-session) describes.
With Entra, the session at Microsoft stays.
On OVHcloud dev, a click on *Microsoft* after the sign-out opened the start page again without a password (tested on 2027-01-02).
On a shared computer, also sign out at Microsoft.
A token from `/token` stays valid until it expires, because sign-out does not revoke it.
When the session of OAuth2-Proxy is already gone, the first click returns to the start page and the second click signs out.
Valkey keeps the sessions in memory only, so a restart of Valkey ends every session.
A browser then signs in again without a password while its Zitadel session lives.
To end every session at once, follow [Hoe lang toegang blijft](reference/zitadel-entra.md#hoe-lang-toegang-blijft).

On a new installation, self-registration is off, so nobody creates an account through the login page.
An existing installation keeps its login policy and still allows registration until you turn it off, as the last steps below describe.
An external IdP with creation allowed still creates a Zitadel user at the first sign-in.
The Compose recipe (`just demo-accounts`) and `just azure-up` add the Entra IdP this way with `entra.secrets` in `~/.config/platform/`, and so does path C (`just padc-oidc <env>`).
The function `ensure_entra_idp` in `src/srdp/setup/local_secrets.py` sets `isCreationAllowed`.
The chart itself adds no IdP.
Every account of that Entra tenant can then sign in, and opens only the hub until an administrator gives it a role.
The setting `AllowRegister` does not cover this path.
Without such an IdP, a user exists only when an administrator adds one.

To add a user:

1. Sign in to the Zitadel console at `https://auth.<domain>/ui/console` as an administrator.
2. Open *Users*.
3. Select *New*.
4. Enter the user name, the e-mail address and the name.
5. Set an initial password.
6. Give the initial password to the user.
7. Give the user the role `platform-user`, as [Give a user access](#give-a-user-access) describes.

The user changes the password at the first sign-in.
SRDP configures no SMTP server, so Zitadel sends no e-mail.

The recipe that creates the OIDC client also sets the login page of an existing installation.
These recipes are `just docker-oidc`, `just local-oidc` and `just padc-oidc <env>`.
An organization with its own login policy keeps that policy, so set *Ignore unknown Usernames* there yourself.

The setting for self-registration applies when Zitadel creates its instance.
To turn self-registration off on an existing installation:

1. Open *Default settings* in the Zitadel console.
2. Open *Login Behavior and Security*.
3. Turn off *User Registration allowed*.
4. Turn off *Organization Registration allowed*.

### Limit on login attempts

Traefik limits the login attempts of each client address on `auth.<domain>`.
One address can make 30 attempts at once.
While its attempts continue, it gets 10 new attempts per minute.
Traefik answers a request above the limit with HTTP 429, and the request does not reach Zitadel.

The limit counts each form that the login page sends, and each request to the Zitadel API that checks a password.
Pages, scripts, OIDC discovery, signing keys and token requests do not count.
The login page and the API each have their own count.

A login with a password or through Entra takes two attempts.
So 15 colleagues behind one address can sign in at the same moment, and then five more per minute.
That is about 150 colleagues in half an hour.
A session lasts 12 hours, so most users sign in once a day.

To change the limit:

1. Estimate how many people behind one address sign in at the same moment.
2. Set the burst to two times that number.
3. On Compose and on kind, set `attempts_per_minute` and `attempts_burst` in the `[login]` table of `srdp.toml`.
4. On another cluster, set `loginRateLimit.perMinute` and `loginRateLimit.burst` in the values of the chart.
5. Deploy again with the recipe of your target.

Keep both numbers as low as your organization allows, because a higher number also gives an attacker more guesses.
The value 0 for the number per minute turns the limit off.

Traefik counts the address of the connection and ignores `X-Forwarded-For`.
An IPv6 client counts as its `/64` network.
The address depends on the target:

| Target | Address that Traefik counts |
|:---|:---|
| Path C on OVHcloud | The client, from the PROXY header of the load balancer. Traefik trusts that header only from the subnet of the environment. |
| Another cluster with a load balancer | The client, when the Service of Traefik has `externalTrafficPolicy: Local` and the load balancer keeps the source address. `values-prod.example.yaml` sets the first part. |
| Compose under rootless Podman, as on the demo-host | One address for all clients outside the stack, so they share one limit. |

A load balancer that replaces the source address needs the PROXY protocol on both sides.
Without it, all users share one limit.
Rootful Docker, Docker Desktop, kind and the load balancers of other clouds are not tested.

Each Traefik pod keeps its own count in memory.
The chart runs one pod.
With more pods, one address gets the limit once per pod, and a restart clears the count.

Zitadel can also lock an account after a number of wrong passwords.
That policy is off by default in Zitadel, and SRDP leaves it off, as [ADR-0014](adr/0014-ingress-and-login.md#when-the-login-fails) decides.
With the policy on, anyone who knows a login name can lock a colleague out.
The limit makes guessing slower, and it does not replace a strong password and MFA.

### Give an administrator access

The recipes that create the OIDC client also create the roles `platform-admin` and `platform-user`.
These recipes are `just docker-oidc`, `just local-oidc` and `just padc-oidc <env>`.
They give `platform-admin` to the first administrator while nobody has the role.
[Sign in](03-configuration.md#sign-in) gives the login name of that user.
To give the role to another administrator, follow the steps below and select `platform-admin`.

### Give a user access

An administrator gives each colleague the role `platform-user`.
A colleague who needs HR data also gets `hr-reader`.

1. Sign in to the Zitadel console at `https://auth.<domain>/ui/console` as an administrator.
2. Open *Projects* and select the project `srdp`.
3. Open *Authorizations*.
4. Select *New* and select the user.
5. Select the roles of the user.
6. Select *Save*.
7. Ask the user to open `https://<app>.<domain>/oauth2/sign_in` and to sign in again.

A new role is only in a new token.
A removed role works until the current token expires.

### Least Privilege

Every part of SRDP gets only the access it needs.
SRDP applies this to what an image contains, who runs it, what it can change and which credentials it holds.

- A builder stage installs the packages, and the runtime stage has no package manager.
- The runtime stage has no shell.
- The Dagster image keeps `bash`, because the upstream Helm chart starts its pods with it.
- The example code location image keeps `tail`, which Dagster uses to capture step logs.
- Every image that SRDP builds runs as a non-root user.
- In production, Docker Compose starts one short root job.
  It gives the certificate directory to Traefik's user and then exits.
- In local development, Compose runs Traefik as your own user, so that it can read the private key of the local certificate.
- The SRDP services, Traefik, oauth2-proxy and Marquez have a read-only root filesystem, no capabilities and no privilege escalation.
- In Kubernetes, each service reads its credentials from its own Secret.
- Docker Compose reads them from `.env`.
- With S3 storage, the apps get a read-only key.
  Only Dagster and the setup service get the key that can write.
- The code of path C gives each service its own S3 key, which opens only its own layers.
  Dev uses these keys since 2026-12-25, and `just padc-s3-key-check dev` passed there.
  Stage and prod did not run live.
  The key of `hr` opens all layers, because `hr` writes the whole chain and runs the lake maintenance.
  The key of `duckdb-ui` can read all layers.
  If a key leaks, follow the [runbook for a leaked key](12-leaked-s3-key.md).

### Penetration Test

On 2026-12-26 an authorized penetration test of the SRDP demo ran with [Strix](https://github.com/usestrix/strix) 1.8.1.
The sandbox image was `ghcr.io/usestrix/strix-sandbox:1.4.2@sha256:278421f85a204e4c406e4924277624607bf57eb9cd540ec8ca5ce3eb6011f759`, pinned by digest.
The model was `chatgpt/gpt-5.6-luna` on a ChatGPT subscription, set through `STRIX_LLM` in `~/.config/platform/strix.secrets`.
The intended target was the Compose stack on the demo-host at commit `ab7f98f`, with synthetic data only.
On that date only a white-box scan of a clone at that commit ran.
The first live run followed on 2026-12-27.
The recipe `just demo-host-pentest` starts a `deep` run and reads its secrets from `~/.config/platform/strix.secrets`.
`just demo-host-pentest quick` starts a short run, which is too short for all goals and only shows that the recipe works.
No report, log or `strix_runs/` directory lands in the repository, and `.gitignore` excludes `strix_runs/`.
Since issue #707 a `quick` or `deep` run also gets the draft security advisories of the repository.
Strix first tests freely and then tests each known finding again.
The recipe reads the advisories with `gh`, so the account that starts the run must be able to read them.
The recipe stops when it cannot read them, so a run never skips this retest without a message.
The text of the advisories goes to the model provider of the run.

The ChatGPT subscription blocks the `gpt-6.2` models for this work through its content guardrails.
The `gpt-5.6` family passes the guardrail, so the test used `gpt-5.6-luna`.

**White-box scan (step 1a).**
Strix scanned a clone of the repository in `quick` mode with `--max-turns 30`.
The run took about five and a half minutes.
The subscription reports no per-call cost, so `--max-turns` bounds the run instead of `--max-budget`.
The scan recorded 21 surfaces and reached the turn limit before it wrote its final report.
It filed one finding of severity medium, found no issue on 13 surfaces, ruled out 3 and marked 4 as not applicable.
Four agents did not finish, so the result is incomplete.
Strix recorded no result for information disclosure, insecure deserialization and race conditions.

The finding was a world-readable secrets file in the GCP deploy template `deploy/opentofu/gcp/startup-script.sh.tpl` (CWE-732).
The template wrote deploy secrets to a `.env` file and then set the whole checkout to mode 777.
The GCP module had no owner and no deployment, so the severity stayed medium.
[Issue #617](https://github.com/ceferonl/polder/issues/617) removed the whole module, because this demo does not use Google Cloud.

Strix ruled out these three suspicions, because they are no real weakness:

| Suspicion | Reason |
|---|---|
| SQL injection in the catalog routes of `src/srdp/api/main.py` | `sql_identifier` escapes quotes, the existence checks use bound parameters, and `limit` must be an integer. |
| Reflected XSS on `/token` in `src/srdp/api/main.py` | `escape()` runs on the header values before they enter the HTML. |
| SQL injection in the OEAPI routes | The queries use bound parameters, and the routes accept only valid UUIDs and bounded paging. |

Two investigations were still open when the scan reached the turn limit.
The maintainer assessed both on 2026-12-27, and neither is a real vulnerability in this demo:

| Suspicion | Reason |
|---|---|
| `POST /ingest/income` in `projects/cbs-example/api/app.py` accepts each signed-in user and checks only the province names | The route demonstrates push-based ingestion and changes only the example data of `cbs-example`, which a new run restores. Since #677 the route asks for `platform-admin`, also inside the network. |
| Three advisories for `orjson` 3.11.9 (CVE-2026-120506, CVE-2026-111182 and CVE-2026-111189) | The code of this repository does not call `orjson`, and the packages that do call it get no input from outside. The assessment per advisory is in [pull request #242](https://github.com/ceferonl/polder/pull/242) and [pull request #492](https://github.com/ceferonl/polder/pull/492). dlt 1.34.0 replaced `orjson` with `meteorjson`, so `uv.lock` no longer has it (#682). |

**Trial run on the demo-host (step 1b).**
On 2026-12-27 `just demo-host-pentest quick` ran against the live stack at commit `344621c5`.
The run took 4 minutes and 59 seconds, with the same version of Strix, base image and model as the white-box scan.
Strix reported a cost of $0.00, because the subscription has no per-call cost.
It reviewed 25 surfaces on 11 hosts and filed no finding.
It found no issue on 22 surfaces, ruled out 2 and left 1 for a follow-up.

The result covers mainly the outside of the stack.
Strix got no stable browser session for the viewer account.
The tokens that it requested for the service accounts held no roles.
The run therefore says nothing about the separation between roles.

In the sandbox every `*.srdp.localhost` name resolves to loopback (RFC 6761), where Traefik does not listen.
The recipe builds a sandbox from `deploy/pentest/Dockerfile` that relays `127.0.0.1:443` to Traefik on the network `srdp-app`.
The stack does not change for a run.

**Deep run (step 2).**
On 2026-12-27 a complete deep run ran against the live stack at commit `344621c5`.
The instructions give the role token request and the viewer browser login, so the run tested the roles and the pages behind the login.
A first attempt on the ChatGPT subscription reached its usage limit after about 21 minutes, within a 5-hour window, and stopped before it finished.
The complete run then used a pay-per-token model, DeepSeek V4.1 Flash on Azure AI Foundry, which has no such window.
That model first needed its Azure deployment token-rate limit raised, because the parallel agents exceeded the default quota.
The complete run reviewed 78 surfaces in about 21 minutes and cost about four dollars.
It filed eight findings, one high, three medium and four low.
These are open weaknesses of the running stack, so this page holds no detail, and they went to a private security advisory as `SECURITY.md` describes.
A capped run continues with `just demo-host-pentest resume <run>`, which resumes the scan instead of starting it again.
[Issue #618](https://github.com/ceferonl/polder/issues/618) tracks this work.

**Coverage per goal.**

| Goal | Tested live | Result |
|---|---|---|
| Traefik and oauth2-proxy entry | Yes | Covered |
| Zitadel login, self-registration and tokens | Yes | Covered |
| OEAPI API JWT check, roles and cross-role access | Yes, with the role and no-role tokens | Covered |
| Web interfaces behind the login | Yes, with the viewer session | Covered |

The findings across these goals are in the private security advisory.

**Deep run after the version upgrades (step 3).**
On 2026-12-29 a new deep run ran against the live stack at commit `df53ad2a`, with the maintainer's approval.
That commit has Zitadel 4.23.2, oauth2-proxy 7.15.6 and Dagster 1.13.35.
The run used the same version of Strix, sandbox image and model as the complete run of step 2.
`just strix_deep_budget=10 demo-host-pentest deep` lowered the cost limit to 10 dollars.
The run finished in about 39 minutes and cost 4.83 dollars.
All 12 agents finished, and the run reviewed 88 surfaces without a recorded gap.
It covered the four goals of the table above again.
It filed eight findings, one high, six medium and one informational.
These severities come from Strix.
The maintainer assessed each finding on the same day, and the assessment is in the advisory.
The findings, and the state of the findings of step 2, are in a private security advisory as `SECURITY.md` describes.

The run has these limits:

- The proxy tools of Strix did not start, as in step 2, so the agents sent their requests without them.
- OpenMetadata did not run, so the run tested only its entry.
- The run had no browser account without a role, so it tested the separation between roles only with tokens.
- OVHcloud dev was not a target.

A surface without a finding is no proof that the surface is safe.
[Issue #703](https://github.com/ceferonl/polder/issues/703) tracks this work.

#### Topics of a run

`deploy/pentest/strix-instructions.md` gives each topic a goal, a limit and the evidence that counts.
Since issue #735 a run also covers these topics:

- small findings that together give more access
- the traces that the test leaves in the logs
- the time that an old session or token works after an administrator ends it
- the behavior at many requests, with a fixed maximum
- entries that nobody expects

Two topics need a wider scope, and they stay off until the maintainer approves them:

| Topic | What it needs first |
|---|---|
| An attacker who is already inside, in one container or with one leaked key | A design with a technical boundary, and approval that names the container or the key and the period ([issue #751](https://github.com/ceferonl/polder/issues/751)) |
| The gateway and the portal on OVHcloud dev | Approval, a recipe that can reach dev, and the conditions of OVHcloud for a technical audit ([issue #752](https://github.com/ceferonl/polder/issues/752)) |

OVHcloud lets customers do [technical audits, which include intrusion tests](https://www.ovhcloud.com/en-gb/personal-data-protection/security/), on the services that it hosts for them.
The conditions are in the contract, or OVHcloud sets them on request.
A [vulnerability scan of an own Public Cloud instance](https://docs.ovhcloud.com/en/guides/account-and-service-management/account-information/security-specification-pci) needs no notice.
We found no rule for a penetration test on Managed Kubernetes.
So ask OVHcloud for the conditions before the first run against dev, and keep the answer with the report.

To approve a topic, change the section "Topics that need a wider scope" of the instructions in a pull request, and undo that change after the run.
The maintainer also approves each run itself, with or without a wider scope.

The instructions steer the model, and they are not a technical boundary.
The [command line of Strix](https://docs.strix.ai/usage/cli.md) has no option that limits the hosts or the tools of a run.

No run has used these topics yet.
The first one is the new run of [issue #707](https://github.com/ceferonl/polder/issues/707).

#### Compare a run with the logs

A run asks Strix for a timeline at the end of `penetration_test_report.md`, in the directory of the run under `~/.local/state/platform/strix/strix_runs/`.
The timeline starts with the address of the sandbox, and then has one row per step:

| Start (UTC) | End (UTC) | Goal | Host | Path | Account | Status |
|---|---|---|---|---|---|---|

Loki keeps the logs for seven days, so do the comparison in the week of the run.

1. Before the run, check that the monitoring runs, because a run without Loki leaves nothing to compare.
2. During the goal "End of access", end the access of the test accounts as [Hoe lang toegang blijft](reference/zitadel-entra.md#hoe-lang-toegang-blijft) describes, and write down the UTC time of each action. This goal is the last one of a `deep` run. A restart of Valkey ends the session of every user, so tell the other users first.
3. After the run, open the dashboard "SRDP: logs per container" in Grafana, and set the time range to the start and the end of the run.
4. Choose the container `srdp-traefik`. Each line of its access log has the client address, the UTC time, the method, the path, the status and the router.
5. Look up each row of the timeline by the address of the sandbox, the time and the path. The log has no host name, so use the router to tell the hosts apart.
6. For a step on the login, the API or the gateway, also choose the container of that service.
7. Write down for each row if a log line exists, if an alert fired, and if a person got a message.
8. Put the result with the findings in the private advisory. Put only the number of steps with and without a trace on this page.

Strix writes the timeline itself, so a row can be missing or wrong.
Also look for log lines from the address of the sandbox that have no row in the timeline.
A step without a log line is a result too, and it shows where an attack stays unseen.

Compose has no alert rule for an attack and no receiver for alerts, so the answer for an alert is "no" until [issue #726](https://github.com/ceferonl/polder/issues/726) and [issue #732](https://github.com/ceferonl/polder/issues/732) are done.

#### When we repeat a test

We start a `deep` run at each of these moments:

- after a series of changes to an entry, a role, a key or the alert rules
- before a release that an institution starts to use
- before an environment becomes available to users for the first time, with approval for that target
- at least every six months while the platform is in use, also without changes

This schedule is our own choice, because no source sets a number for a platform like this one.
The sources that name a number ask for a test at least every year, and [Zelf testen](reference/aof-verdediging.md#5-zelf-testen) lists them.
We chose six months because a test only says something about [the day of the test](https://www.ncsc.gov.uk/guidance/penetration-testing).

## Reporting and Standards

Report a vulnerability through [GitHub's private vulnerability reporting](https://github.com/ceferonl/polder/security/advisories/new).
The [security policy](https://github.com/ceferonl/polder/blob/main/SECURITY.md) has the details.
[Verdediging tegen aanvallen met AI-agents](reference/aof-verdediging.md) compares the controls with the advice of the Cloud Security Alliance, CISA and NCSC-UK against automated attacks.
SRDP does not claim compliance with a standard.
The controls on this page can support the supply chain part of an assessment under NEN 7510, ISO 27001, NIS2 or the EU Cyber Resilience Act.
