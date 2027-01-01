---
title: Troubleshooting
icon: lucide/life-buoy
---

# Troubleshooting

### Ingress returns 404 or invalid cert

- Make sure the TLS secret `custom-ingress-cert` exists in the `srdp` namespace (`kubectl get secret custom-ingress-cert -n srdp`).
- For production, Traefik uses Let's Encrypt via the ACME TLS challenge; verify that `global.certResolver` and the ACME email are set in `values-prod.yaml`.
- Regenerate with `mkcert` if the hostnames or IP changed (local dev).
- On a cluster other than kind, confirm that DNS (or your hosts file) points the hostnames to the Traefik IP. `*.srdp.localhost` needs no entries.

### A request returns `400 Bad Request`

- Possible cause: the path holds an encoded character that Traefik refuses (CVE-2025-66490).
- Traefik refuses `%5C`, `%00`, `%3B`, `%25`, `%3F` and `%23` on every route.
- Traefik refuses `%2F` on every route except the Marquez UI.
- Fix: send the request without the encoded character in the path.
  [Traefik](04-architecture.md#traefik) describes the filter.

### Helm stops with `additional properties 'certResolver' not allowed`

- Cause: your values file still sets `traefik.certResolver`.
  The full error is:

  ```text
  Error: values don't meet the specifications of the schema(s) in the following chart(s):
  traefik:
  - at '': additional properties 'certResolver' not allowed
  ```

- Fix: move the value to `global.certResolver`.
  Then deploy again.
- [Deploy with Helm](06-deployment.md#7-deploy-with-helm-staged-rollout) lists the other renamed Traefik keys.

### `kind create cluster` fails with "port is already allocated"

- `deploy/kubernetes/kind-config.yaml` maps host ports 80 and 443, which `deploy/docker/docker-compose.yml` also publishes.
- On every host except Linux with rootless Podman, stop the Compose stack (`just docker-down`) and create the cluster again.
- On Linux with rootless Podman the cluster uses `127.0.0.2`, so a Compose stack that listens only on `127.0.0.1` can keep running.
  The demo-host stack does that.
  A stack from `just docker-up` listens on all addresses, so stop it.
- If the error stays, check what holds the port with `lsof -i :443`.

### `kind create cluster` fails with "Delegate=yes" on rootless Podman

- The full error is:

  ```text
  running kind with rootless provider requires setting systemd property "Delegate=yes"
  ```

- Cause: Podman reports `CPUShares=false` in `docker info`, although the `cpu` controller is delegated.
- Fix: create the cluster with `just kind-up`.
  On Linux with rootless Podman, this recipe selects a `docker` shim that corrects the field.
  The recipe itself needs no `sudo`.
- The host must let users bind ports from 80, because the cluster uses ports 80 and 443.
  The kernel default is 1024, and then `just kind-up` fails on the port bind.
  Set this one time, with `sudo`.
- The user socket `podman.socket` must be on.
  [The host requirements of the demo-host](demo/demo-host-runbook.md#hostvoorwaarden) give the commands for both settings.
- The recipes need the `docker` CLI and the API socket of Podman.
- The recipes write the cluster to their own kubeconfig, `~/.kube/srdp-kind.yaml`, and leave `~/.kube/config` unchanged.
  For your own `kubectl` commands, run `export KUBECONFIG="$HOME/.kube/srdp-kind.yaml"`.
- The cluster listens on `127.0.0.2`, and the `*.srdp.localhost` names point to `127.0.0.1`.
  A browser goes to `127.0.0.1`, so it does not reach this cluster.
  It can open a Compose stack on the same host instead, so do not enter the admin password of the kind cluster there.
  A browser login was not tested on this setup.
- The recipes tag the images `:dev`, and a Compose stack on the same host can use the same tags.
  A running container keeps its image, but a later start from the tag takes the new image.
  A `docker` command in your own shell can fail to reach Podman.
  Then run `export DOCKER_HOST="unix://${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/podman/podman.sock"`.
  Before you build, note the image ID of each tag:

  ```bash
  docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' | grep ':dev '
  ```

  After the build, set each old tag that the stack uses again with `docker tag <image-id> <name>:dev`.
  Here `<name>` is the part before `:dev` in that list.
- The cluster can exist while `~/.kube/srdp-kind.yaml` is missing, and then `kubectl config use-context` fails.
  Set `DOCKER_HOST` as shown above if needed.
  Then run `KUBECONFIG="$HOME/.kube/srdp-kind.yaml" kind export kubeconfig --name srdp`.
- After `just local-deploy`, you can reach the cluster with `curl`.
  Give `curl` the address:

  ```bash
  curl --resolve auth.srdp.localhost:443:127.0.0.2 --cacert "$(mkcert -CAROOT)/rootCA.pem" https://auth.srdp.localhost/debug/healthz
  ```

  The answer is `ok`.
- A pod or container that fails with `disk quota exceeded` can mean that your kernel keyrings are full.
  Check the count with `grep "^ *$(id -u):" /proc/key-users`.
  The fourth column shows the used keys and the limit.
  In one run of `just kind-up` and `just local-deploy`, the count went from 82 to a peak of 144, with a limit of 200.

### Pods stuck in `Pending`

- Check storage and DB connectivity: `kubectl describe pod <name> -n srdp`.
- PostgreSQL runs in-cluster; verify the service is up and its PVC is bound:
  - Local (standalone): service `db-postgresql`, PVC `data-db-postgresql-0`
  - Production (replication): service `db-postgresql-primary`, PVC `data-db-postgresql-primary-0`

### A pod restarts with `OOMKilled`

- Cause: A container used more memory than its limit.
- Find the container with `kubectl -n srdp describe pod <name>`.
- Fix: Raise `<component>.resources.limits.memory` in your values file, for example `api.resources.limits.memory`.
  Then deploy again.
- A code location is a list entry, so follow the list rule in [Resource requests and limits](06-deployment.md#resource-requests-and-limits).
- DuckDB takes 80 % of the memory limit of its container, so a heavy query in the DuckDB UI or marimo can need a higher limit.
- A Dagster run pod takes its limit from the `dagster-k8s/config` tag of its job.
  Without that tag, it takes the limit of its code location.
- Marquez has a fixed Java heap in `marquez.javaOpts`.
  Raise it together with `marquez.resources.limits.memory`.
  Keep it at half of the limit or less.
  A full heap stops the process (`ExitOnOutOfMemoryError`), so the pod then restarts without `OOMKilled`.
- The integration layer runs in the namespace `integration`.
  Find the container that restarts with `kubectl -n integration describe pod <name>`.
- The Java heap of the integration layer is in `<component>.javaOpts`, for example `uc3.javaOpts`.
  Raise it together with `<component>.resources.limits.memory`.
  Follow [Resource requests and limits of the integration layer](06-deployment.md#resource-requests-and-limits-of-the-integration-layer).
- A full Java heap in the integration layer can leave the pod `Running`.
  Search the logs of the pod for `OutOfMemoryError`.

### A pod is missing and the events show `exceeded quota`

- Cause: The `ResourceQuota` of the namespace has no room for the pod.
- Check the refusal with `kubectl -n srdp get events` (reason `FailedCreate`).
- Check what the namespace uses with `kubectl -n srdp describe resourcequota`.
- Fix: Raise the quota, or lower the requests or limits in your values file.
- The integration layer runs in the namespace `integration`.
  Use `-n integration` in these commands for its pods.
- An event with `failed quota` and `must specify limits.cpu` means that a container has no resources.
  Add `resources` to that container, for example in a list that your values file repeats.

### LoadBalancer stays in `Pending`

- Traefik needs a LoadBalancer-capable environment. Check the quotas of your OVHcloud Public Cloud project and that the service type is `LoadBalancer` (see `values-prod.yaml`).

### OAuth login loops or 401s

- Ensure `global.domain`, `zitadel.zitadel.configmapConfig.ExternalDomain`, and the `oauth2-proxy.extraArgs` cookie/whitelist domains all match the URL you are using.
- Run `just docker-oidc` or `just local-oidc` again.
  It adds missing redirect URIs and gives OAuth2-Proxy the client of the Zitadel app.

### OAuth2-Proxy does not start, or no app opens

- Cause: OAuth2-Proxy cannot reach Valkey.
  Its log shows `unable to set a redis initialization key`.
- Check the container `srdp-valkey` on Compose, or the pods with `kubectl -n srdp get pods -l app=valkey` on Kubernetes.
- Check that the Secret `srdp-valkey` with the key `password` exists, as [Upgrade to the session store](06-deployment.md#upgrade-to-the-session-store) describes.
- While Valkey is down, no browser gets into an app.
  On Compose, a call with a Bearer token keeps working while OAuth2-Proxy runs.
  On Kubernetes, the readiness probe of OAuth2-Proxy also checks Valkey, so the pod is not Ready after about 40 seconds.
  Do not rely on calls with a Bearer token then.
  In one test they kept working for 90 seconds, and in another test they timed out after 53 seconds.
- After Valkey returns, the old cookie is refused, and the browser comes back without a password.

### Sign-out does not end the session

- The first click on *Uitloggen* returns to the start page, and you are still signed in.
  The session of OAuth2-Proxy was already gone, for example after a restart of Valkey.
  Click *Uitloggen* again.
- The log of OAuth2-Proxy shows `error while calling backend logout`.
  Zitadel did not answer, so its session stays.
  Sign-out then takes up to 30 seconds and goes on.
  Sign in and sign out again when Zitadel answers.
  This line in the container log of OAuth2-Proxy holds the ID token.
  Read the line in Loki, where Alloy redacts the token.
  Do not share the line from the container log.

### The login page shows `An internal error occurred`

- Possible cause: one client address made more login attempts than the limit allows, and Traefik answers HTTP 429.
  The access log of Traefik shows the 429, and the network tab of the browser shows it too.
  Behind a shared address, such as an office network, the attempts of all colleagues count together.
- Wait one minute, and then sign in again.
- If this happens often, raise the limit as [Limit on login attempts](security.md#limit-on-login-attempts) describes.
- If users at different locations get the error at the same moment, look at the client address in the access log of Traefik.
  One address for all users means that the load balancer does not give Traefik the address of the client.

### Dagster, the SQL console, Marquez or Grafana refuses access

- A page that names a role means that your account does not have that role.
  Ask an administrator for the role, as [Give an administrator access](security.md#give-an-administrator-access) describes.
  Then use the link on the page to sign in again.
- An error 503 with `Role check not configured` means that the API has no project ID.
  Run `just docker-oidc` on Compose, or `just local-oidc` on kind.
  On the other clusters, create the ConfigMap `srdp-oeapi` with `just prod-demo-accounts`.
- An error 500, 502 or 503 without that text means that Traefik got no answer from the API.
  Start the API, because Traefik refuses these apps without it.
- A browser that returns to the login page again and again can mean that the project ID is wrong.
  Run the same recipe again.

### A connection between two pods times out

- The chart refuses a connection that `deploy/kubernetes/srdp-chart/templates/networkpolicies.yaml` does not name.
  Run `kubectl -n srdp get networkpolicy` to see the policies.
- For a new connection inside the chart, add the client to the policy of the service, and change the table in `tests/deploy/test_chart_network.py`.
- For a client outside the chart, such as your own ingress controller, add a NetworkPolicy to your own deployment.
- To find out whether a policy is the cause, set `networkPolicies.enabled: false` on a test cluster.

### Browser rejects the self-signed cert

- Run `just docker-tls` or `just local-tls` again, which installs mkcert's local CA into your system trust store, and restart the browser.
- Firefox keeps its own trust store, so it may need `certutil` (NSS tools) installed before `mkcert` can add the CA there.

### ACME errors / rate limits

- Let's Encrypt blocks `nip.io` frequently and requires public reachability on ports 80/443. Open those ports on the load balancer/security group, or temporarily point Traefik to the staging CA until production issuance succeeds.
- After `just prod-traefik-only`, the Traefik log shows `rejectedIdentifier` for `auth.load_balancer_ip.nip.io`.
  This is the placeholder in `values-prod.yaml`, and the error stops when you fill in the domain.

### Zitadel restarts a few times on the first Kubernetes install

- Cause: Helm starts the Zitadel pod before the hooks that create its tables have run, so it exits with `relation "queue.river_queue" does not exist` and Kubernetes restarts it.
- Fix: none needed. It starts once `zitadel-init` and `zitadel-setup` have completed, usually after 1 to 3 restarts. Check the hooks with `kubectl -n srdp get jobs`.
- Compose is not affected, because `depends_on` orders the steps.

### Zitadel login-client missing

- Cause: The setup Job of Zitadel makes `login-client` only on an empty database.
  If the database already holds Zitadel data, the Job does not make the Secret again.
  The pod of the login page then waits with `secret "login-client" not found`.
- Fix after a restore: Apply the saved Secret `login-client`.
  Apply `iam-admin-pat` and `iam-admin` from the same backup too.
  If the install uses the platform layer (`values-platform.yaml`), also run `just prod-demo-accounts <folder>`.
  Use the folder of the saved service accounts.
  This creates the ConfigMap `srdp-oeapi`, and without it the API of that layer does not start.
  An install without this layer does not need this command.
  [Backup and recovery](06-deployment.md#backup-and-recovery) lists all Secrets to save.
- Fix in an environment without data: Use an empty database.
  Then run the chart again.
  Do not do this in an environment with data, because it deletes all users and apps in Zitadel.

### Dagster or Zitadel fails with `password authentication failed`

- Cause: The role's password doesn't match its Secret, for example `dagster` and `srdp-dagster` (key `postgresql-password`), `zitadel` and `srdp-zitadel` (key `db-password`), `ducklake_writer` and `ducklake_reader` with `srdp-ducklake-pg-writer` and `srdp-ducklake-pg-reader` (key `password`), or `ods_writer` and `ods_reader` with `srdp-ods-pg-writer` and `srdp-ods-pg-reader` (key `password`), or the `srdp-setup` Job that creates and re-syncs it didn't run or failed.
- Check the Job's logs with `kubectl -n srdp logs job/srdp-setup`.
  The Job stays until the next install or upgrade, so its logs show the last run, failed or successful.
  A missing `SETUP_PASSWORDS__<ROLE>` fails the Job before it touches Postgres.
- Fix: rerun `helm upgrade` (or `just local-deploy`).
  The Job creates any missing role or database and resets every configured role's password, keeping existing data.
- If the pods don't recover on their own, run `kubectl -n srdp rollout restart deploy/srdp-dagster-webserver deploy/srdp-dagster-webserver-read-only deploy/srdp-dagster-daemon deploy/srdp-dagster-user-deployments-cbs-example`.

### An app fails with `permission denied for table ducklake_metadata`

- Cause: The `ducklake_reader` role has no `SELECT` on the catalog tables, because the `srdp-setup` Job or service did not run or failed.
- Fix: Check the logs of the setup Job (`kubectl -n srdp logs job/srdp-setup`) or service (`docker logs srdp-setup`) and rerun the deploy.
  Setup grants the rights and creates the catalog tables on every run.
- With `setup.manageDatabases: false`, grant the rights yourself, as the deployment page describes.

### An asset fails with `could not resize shared memory segment`

An asset stops with `Failed to probe DuckLake metadata`, and the message ends with `No space left on device`.
Postgres has no room left in `/dev/shm`.
Each connection to DuckLake reads the whole catalog, and Postgres uses `/dev/shm` for the parallel part of that query.
The use grows with the number of tables in the catalog and with the number of steps that run at the same time.

The Compose stack gives Postgres 1 GB since #718.
An older stack has the default of the container engine, which is 64 MB.

1. Show the size and the use.

   ```bash
   docker exec srdp-postgres df -h /dev/shm
   ```

2. Deploy the current version of the stack, so that Compose creates the Postgres container again with 1 GB.

### The nightly backup fails with `LakeLockedError`

- Symptom: The log of the container `backup` ends with `LakeLockedError` and `the file lock of catalog ducklake is still held after 0:30:00`.
- Cause: Another session holds the file lock of DuckLake for more than 30 minutes.
  That session is the DuckLake maintenance, another backup or a `psql` session with the lock.
- Find the session that holds the lock.
  Without replication, the pod is `db-postgresql-0`.

  ```bash
  kubectl exec -i db-postgresql-primary-0 -n srdp -c postgresql -- bash -c \
    'PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")" psql -X -h 127.0.0.1 -U postgres -d ducklake' <<'SQL'
  SELECT a.pid, a.usename, a.backend_start
  FROM pg_locks l JOIN pg_stat_activity a USING (pid)
  WHERE l.locktype = 'advisory' AND l.objid = 450422 AND l.granted;
  SQL
  ```

  The user `ducklake_writer` is the maintenance in Dagster, and `ducklake_reader` is a nightly backup.
- Fix: Wait until that work is complete.
  Then start a backup by hand, as [Turn on the nightly backup](06-deployment.md#turn-on-the-nightly-backup) shows.
- If the same error comes back each night, change `offsiteBackup.schedule`, so that the backup and the maintenance do not overlap.

### The nightly backup fails with `fill Secret srdp-backup-s3-writer`

- Symptom: The log of the container `backup` shows `Invalid backup config (settings): Value error, fill Secret srdp-backup-s3-writer`.
- Cause: The Secret still holds a value that starts with `CHANGE_ME_`.
  The script `local_secrets.py` creates the Secret with these values.
- Fix: Create the Secret from the OpenTofu outputs, with step 2 of [Turn on the nightly backup](06-deployment.md#turn-on-the-nightly-backup).
  Then start a backup by hand.
- If the Secret does not exist, the pod waits with `CreateContainerConfigError`.
  The fix is the same.

### The nightly backup fails because the dump failed

- First read the log of the container `backup` with `kubectl logs job/<name> -n srdp -c backup`.
  It holds the messages `the dump failed`, `no dump after` and `the dump has no closing line`.
- Then read the log of the container `dump` with `kubectl logs job/<name> -n srdp -c dump`.
  It holds the error of `pg_dumpall`.
- `the dump failed, see the log of the dump container`: `pg_dumpall` stopped with an error.
  With `password authentication failed`, compare the password of the user `postgres` with the key `password` in `srdp-postgres`.
- The pod has the status `Evicted`: The dump or one data file was larger than the work volume.
  Check the status with `kubectl get pods -n srdp -l job-name=<name>`.
  If `offsiteBackup.workSize` is lower than the default of 10Gi, raise it.
  A larger value does not help, because a file larger than 5 GiB makes the backup fail.
- `no dump after 1800 seconds`: The dump took more than 30 minutes, or Kubernetes stopped the container `dump`.
  Look for `OOMKilled` with `kubectl describe pod -n srdp -l job-name=<name>`.
  If you find it, raise `offsiteBackup.dumpResources.limits.memory`.
  The chart has no setting for the limit of 30 minutes.
- `the dump has no closing line`: The dump is not complete.
  Start a backup by hand, and read the log of the container `dump` if the error comes back.
- `the backup ended, no dump` in the log of `dump` is a result of an earlier error.
  Read the log of the container `backup` for the cause.
- Each of these errors leaves no `manifest.json`, so the folder of that night is not a backup.

### The dump on the volume fails with `No space left on device`

- This is the CronJob that writes to a volume in the cluster.
  Its name is `db-postgresql-primary-pgdumpall`, or `db-postgresql-pgdumpall` without replication.
- Cause: The volume is full.
  A Job deletes old dumps only after its own dump is complete, so each next dump fails too.
- Fix: Delete old dumps by hand with the steps below.
  Nobody has tested these steps on a cluster.

1. Set the name of the CronJob, and list the dumps with the newest first.
   The list shows for each dump if it is complete.

   ```bash
   cronjob=db-postgresql-primary-pgdumpall
   script='cd "$PGDUMP_DIR" && df -h . && ls -lht
   for dump in pg_dumpall-*; do
     if tail -c 4096 "$dump" | grep -q "^-- PostgreSQL database cluster dump complete"; then
       echo "complete: $dump"
     else
       echo "NOT complete: $dump"
     fi
   done'
   kubectl create job pgdump-volume --from="cronjob/$cronjob" -n srdp --dry-run=client -o json \
     | jq --arg script "$script" '.spec.template.spec.containers[0].command = ["/bin/bash", "-c", $script]' \
     | kubectl create -f -
   kubectl wait --for=condition=complete job/pgdump-volume -n srdp --timeout=5m
   kubectl logs job/pgdump-volume -n srdp
   kubectl delete job pgdump-volume -n srdp
   ```

2. Write down the name of the newest complete dump, and keep that dump.
   All dumps on a full volume can be old, so do not delete by age.
   If only one dump is complete, delete only the dumps that are not complete, or make the volume larger.
3. Choose the names of the oldest dumps to delete.

   **Warning:** The command below deletes these dumps permanently.
   Make sure that the name from step 2 is not in the command.
   Then run the commands of step 1 again, with the line below in place of the lines from `script=` to `done'`.

   ```bash
   script='cd "$PGDUMP_DIR" && rm -v -- "<name of an old dump>" "<name of an old dump>"'
   ```

4. Start a new dump.

   ```bash
   kubectl create job pgdump-manual --from="cronjob/$cronjob" -n srdp
   ```

5. Wait until the Job `pgdump-manual` is `Complete`, and then delete it.
6. Lower `zitadel-db.backup.cronjob.retentionDays`, or make the volume larger.
   [What the chart backs up](06-deployment.md#what-the-chart-backs-up) shows how to calculate the size.
   Otherwise the volume becomes full again.

### A fresh install on Iceberg

Lakekeeper needs service accounts, and only a running Zitadel can make them.
The first start is therefore on DuckLake.
Do these steps for the Compose stack in this order.

1. Start the stack without `LAKE_FORMAT` and without the profile `iceberg`.
   Use `just docker-up`.
2. Run `just docker-lakekeeper` in a second terminal.
   It stores the project ID and the three accounts in `deploy/docker/.env`.
3. Set `LAKE_FORMAT=iceberg` and `SETUP_GARAGE_ENABLED=true` in `deploy/docker/.env`.
4. Add `iceberg` and `s3` to `COMPOSE_PROFILES` in the same file, for example `COMPOSE_PROFILES=iceberg,s3`.
   Do not use the option `--profile` of `docker compose`, because setup does not see it.
5. Start the stack again with `just docker-up`.

On the shared demo-host stack, follow `docs/demo/demo-host-runbook.md` instead.
On Kubernetes, the header of `values-iceberg.yaml` gives the order.

### `srdp-setup` stops with `Invalid setup config` on Iceberg

`srdp-setup` checks the settings before it changes anything.
Read the message with `docker logs srdp-setup` or `kubectl -n srdp logs job/srdp-setup`.

| Message | Fix |
|:---|:---|
| `LAKE_FORMAT=iceberg needs Lakekeeper and Garage.` | Set `COMPOSE_PROFILES=iceberg,s3` in Compose, or `lakekeeper.enabled: true` in the chart. |
| `The Compose profile iceberg needs the profile s3.` | Add `s3` to `COMPOSE_PROFILES`. |
| `The Compose profile iceberg needs the Garage step of setup.` | Set `SETUP_GARAGE_ENABLED=true`. |
| `LAKEKEEPER_ENCRYPTION_KEY is empty, and Lakekeeper needs it.` The message can also name `OPENFGA_PRESHARED_KEY`. | On a new install, run `just docker-secrets`. If Lakekeeper ran before, restore the old encryption key from your backup. |
| `LAKEKEEPER_AUTHZ_BACKEND is 'allowall', but [setup.lakekeeper] authorization is true in srdp.toml.` | Remove the variable. Only `authorization = false` in `srdp.toml` can turn off the check of privileges. |
| ``Only `authorization` in [setup.lakekeeper] of srdp.toml decides on this, so remove the variable.`` | Remove `SETUP_LAKEKEEPER__AUTHORIZATION` from the environment. |
| `DuckLake (...) and the Iceberg warehouse (...) overlap, and each can delete files of the other.` | Change the bucket or the prefix of the format that holds no data yet. In Compose, set `ICEBERG_S3_BUCKET` or `ICEBERG_S3_PREFIX` when you do not use Iceberg. |

The chart refuses such an overlap too, and `helm` then shows the message with the names of the values.

The profiles must come from `COMPOSE_PROFILES`.
With `docker compose --profile iceberg`, setup does not see the profile and makes no databases, so OpenFGA cannot start.

When `srdp-setup` stops, a Lakekeeper that already ran keeps running with its old settings.
Stop it with `docker stop srdp-lakekeeper` if those settings are not safe.

In the chart, the Lakekeeper pod checks the encryption key itself.
Its init container `check-encryption-key` fails with `The key encryption-key of the Secret srdp-lakekeeper is empty.`

### `lakekeeper-init` fails, and Dagster and the apps do not start

- Cause: The clients of the lake start only after `lakekeeper-init` succeeded.
- Read the message with `docker logs srdp-lakekeeper-init` or `kubectl -n srdp logs job/lakekeeper-init`.

| Message | Fix |
|:---|:---|
| `ICEBERG_CLIENT_ID has no account of Zitadel yet.` The message can also name `LAKEKEEPER_WRITER_USER_ID` or `LAKEKEEPER_READER_USER_ID`. | Follow [A fresh install on Iceberg](#a-fresh-install-on-iceberg). On Kubernetes, create the Secrets of the accounts. |
| `Lakekeeper runs with 'allowall', but LAKEKEEPER_AUTHZ_BACKEND is 'openfga'.`, or the other way around | Lakekeeper still runs with old settings. Start the stack again, so that Compose or Helm replaces it. |
| `Lakekeeper is bootstrapped by another identity than the one in ICEBERG_CLIENT_ID` | See [Lakekeeper is bootstrapped by another identity](#lakekeeper-is-bootstrapped-by-another-identity). |
| `Warehouse 'lake' is at another place than the settings say.` | Restore the settings that the message names. Setup does not move a warehouse. |
| `HTTP 400` on `storage-credential` | Lakekeeper cannot write with its S3 key. Check `LAKEKEEPER_S3_KEY_ID` and `LAKEKEEPER_S3_SECRET`, and the rights of that key on the bucket. |
| `Lakekeeper not ready yet`, 30 times | Lakekeeper does not run. Read `docker logs srdp-lakekeeper`. It stops when it cannot reach the login on `auth.<domain>` or OpenFGA at its start. |

### Lakekeeper is bootstrapped by another identity

- Cause 1: Another account did the first setup of this server.
  Restore the client ID and the secret of that account.
- Cause 2: The first start of this server had the check of privileges off (`allowall`).
  Lakekeeper then stored no administrator, so no account can give privileges after you turn the check on.
  The message is the same, although the account is the right one.
- Fix for cause 2: Follow the steps below, only when you can lose the lake.
- To prevent this, do the first start with `authorization = true`.

Do not use these steps on the shared demo-host stack, because only the `demo-host-*` recipes may change it.
Follow the section "Terug naar DuckLake" in `docs/demo/demo-host-runbook.md` there.

**Warning:** Steps 2 and 4 delete the catalog and the files of all Iceberg tables, and you cannot undo that.
Do these steps for the Compose stack in this order.
They follow from a test on a separate Lakekeeper, and nobody has done them on the full stack.

1. Stop Lakekeeper and OpenFGA.
   The code servers and the apps do not run, because `lakekeeper-init` failed.

   ```bash
   docker stop srdp-lakekeeper srdp-openfga
   ```

2. Drop both databases.

   ```bash
   docker exec srdp-postgres sh -c 'psql -U "${POSTGRES_USER:-postgres}" -d postgres -c "DROP DATABASE IF EXISTS lakekeeper WITH (FORCE)" -c "DROP DATABASE IF EXISTS openfga WITH (FORCE)"'
   ```

3. Start only the code server, which has the S3 key of the writer.

   ```bash
   docker start srdp-dagster-code
   ```

4. Delete the files of the warehouse from the bucket.

   ```bash
   docker exec -i srdp-dagster-code python - <<'PY'
   from srdp.io.iceberg import warehouse_filesystem
   from srdp.io.storage import IcebergS3Settings

   s3 = IcebergS3Settings()
   warehouse_filesystem(s3, None).delete_dir_contents(f"{s3.bucket}/{s3.prefix}", missing_dir_ok=True)
   PY
   ```

5. Check that `[setup.lakekeeper]` in `srdp.toml` has `authorization = true`.
6. Start the stack again with `just docker-up`.
   `srdp-setup` creates the databases, and `lakekeeper-init` makes its account the administrator.
7. Check that `docker logs srdp-lakekeeper-init` ends with `Warehouse 'lake' is ready.`
8. Run `just hr-seed reset` and then `just hr-seed init`, because dlt still has its local state of the old lake.
9. Run the pipelines again.

On Kubernetes, do the same actions on the Deployments and the Postgres server of your install.

### A table exists, but the writer and the reader get `does not exist`

- Cause: The table or its schema was created with `allowall`, and the check of privileges is on again.
  OpenFGA does not know the table, so Lakekeeper hides it from every client.
  A new schema with the same name fails with `Conflict_409`.
- Fix: Turn the check off again, drop the table and the schema, and turn the check on.
  Then run the pipeline again.

### Rotate a key of Iceberg

The writer, the reader and Lakekeeper each have an S3 key.
Setup adds a new key to Garage, and it does not remove the old one.
Do these steps in Compose.

1. Write down the old key ID, for example `LAKEKEEPER_S3_KEY_ID`.
2. Make both the key ID and the secret of that key empty in `deploy/docker/.env`.
3. Start the stack again with `just docker-up`.
   `just docker-secrets` fills in a new key, `srdp-setup` adds it to Garage, and `lakekeeper-init` gives Lakekeeper its key.
4. Check that `srdp-lakekeeper-init` ended with exit code 0.
5. Delete the old key with `docker exec srdp-garage /garage key delete --yes <old key ID>`.

With an external S3 server, make the new key there, change the Secret, and deploy again.

For the secret of a service account, make `LAKEKEEPER_WRITER_CLIENT_SECRET` empty, or the one of the reader or the admin.
Then run `just docker-lakekeeper`.
It makes a new secret, which ends the old one, and it restarts Lakekeeper and its clients.

Do not change `LAKEKEEPER_ENCRYPTION_KEY`.
Lakekeeper then cannot read the S3 key that it stored.
Keep the key in one backup with the databases `lakekeeper` and `openfga`.

### An asset fails with `is partitioned, and LakeIOManager replaces whole tables`

- Cause: The lake IO manager replaces the whole table on every write, so a partitioned asset would keep only its last partition.
- Fix: Remove `partitions_def` from the asset, or give the asset its own `io_manager_key` with an IO manager that writes partitions.
- Check the data of partitioned assets that ran before this check existed. Their tables hold only the partition that ran last.

### An asset fails with `belongs to asset ... Rename one of them`

- Cause: Two asset keys give the same table name. For example, `raw/eu/orders` and `raw/eu_orders` both write to `raw.eu_orders`.
- Fix: Rename one of the two assets.
- After a rename that you want, drop the old table first. The table keeps the name of the old asset as its owner.

### A run stops after 6 hours

- Cause: Dagster stops every run after 6 hours, so a run that lost its worker does not block the queue.
- Fix: Set the tag `dagster/max_runtime` on a job that needs more time. The value is a number of seconds, for example `"43200"` for 12 hours.
- A lost run keeps its place in the queue until this limit.

### Updated container image not picked up after rebuild

- Cause: The default `imagePullPolicy` is `IfNotPresent`. If you rebuild an image with the same tag, Kubernetes keeps using the cached version.
  Local builds use the `dev` tag with `imagePullPolicy: Never`, so `just kind-load-images` followed by a pod restart picks up a rebuild.
- Fix: Bump the image tag in both the build command and `values-prod.yaml`, then redeploy. Alternatively, set `imagePullPolicy: Always` in your values file, but this is slower for routine deployments.

### Load balancer or bucket blocks `tofu destroy`

- Symptom: `tofu destroy` fails on the cluster or on the DuckLake bucket.
- Cause: MKS creates a load balancer for the Traefik `LoadBalancer` Service, and OpenTofu does not track it. A bucket with objects cannot be deleted.
- `just prod-destroy` deletes the Traefik Service and waits 90 seconds, because OVHcloud needed 66 seconds in the live run.
  It then waits until the cloud volumes are gone, because a volume that outlives the cluster keeps costing money.
- Fix: If the load balancer is still there, delete it in the OVHcloud Control Panel under Public Cloud, Load Balancer.
  Empty the DuckLake bucket in the Control Panel under Object Storage, or with an S3 client and the writer key.
  Then run `just prod-destroy` again.
  The state bucket stays.

### `prod-bootstrap` fails with `BucketDoesNotExist`

- Symptom: `just prod-bootstrap` stops with `Error waiting for bucket to be ready` and a `404`, but the bucket exists.
- Cause: The OVHcloud API can return a `404` for a bucket that it has just created, and the provider does not retry.
- A rerun can then fail with `NameAlreadyInUse`.
- Fix: Do this only while the state bucket is empty.
  Run `tofu destroy` in `deploy/opentofu/ovhcloud/bootstrap`, after the `tofu init` from section 2 of the deployment guide.
  If the bucket is not in the state, delete it in the Control Panel under Object Storage.
  Then run `just prod-bootstrap` again.

### New S3 keys fail with `SignatureDoesNotMatch`

- Symptom: A Dagster run fails with `SignatureDoesNotMatch` on the DuckLake bucket, while the pods are `Ready`.
- In the live run, valid keys failed this way for about two minutes, 26 minutes after OVHcloud created them.
  The errors stopped without a change, and the cause is unknown.
- Fix: Wait some minutes and run the job again.
  If the error stays, compare the Secret with the OpenTofu outputs, as section 5 of the deployment guide creates it.

### Traefik stuck in Init

- The Traefik PVC is ReadWriteOnce; if an old pod still holds it, new pods stay in `Init` with a multi-attach warning. Delete the old Traefik pod (or the PVC if needed) so the new pod can mount `/data`.

### Zitadel project and apps missing after a restart (Docker Compose)

- Cause: you ran `docker compose down -v`, which removes all persistent volumes.
- Fix: use `docker compose down` (without `-v`) to stop the stack. Only use `-v` when you intend to reset all data.

### A changed configuration file has no effect (Docker Compose)

- Symptom: You change a mounted file, such as `config/alloy/config.alloy` or `deploy/docker/marquez.yml`, and run `just docker-up -d` again.
  The service keeps its old configuration.
- Cause: Compose recreates a container when its definition or its image changes. It does not compare the content of a mounted file.
- Fix: Recreate the service, for example with `just docker-up -d --no-deps --force-recreate alloy marquez`.
  Use the same arguments with `just platform-up` or `just integration-up` if you started the stack with that recipe.
