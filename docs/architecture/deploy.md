---
area: deploy
summary: Zet het platform neer op Compose en Kubernetes, en regelt back-up en herstel.
paths:
  - path: deploy
    summary: Bevat de Compose-bestanden, de Helm-charts, de Flux-manifesten, de OpenTofu-code en de lijst met secrets.
  - path: src/srdp/setup
    summary: Bereidt een omgeving voor met herhaalbare stappen voor databases, opslag, sleutels en het beheer van omgevingen.
  - path: src/srdp/backup
    summary: Kopieert een Postgres-dump en de DuckLake-bestanden als één paar naar de back-upbucket.
  - path: src/srdp/hub
    summary: Toont de startpagina met een overzicht van de onderdelen van het platform.
  - path: config/traefik
    summary: Stelt de routering, TLS en de limiet op inlogpogingen van Traefik in.
  - path: config/haproxy
    summary: Beperkt via een socketproxy welke delen van de container-API Alloy kan lezen.
  - path: config/prometheus
    summary: Stelt in welke doelen Prometheus uitleest.
  - path: config/grafana
    summary: Bevat de dashboards en databronnen van Grafana.
  - path: config/loki
    summary: Stelt de logopslag van Loki in.
  - path: config/alloy
    summary: Laat Alloy de containerlogs verzamelen.
  - path: Justfile
    summary: Bundelt de taken om het platform te bouwen, te starten en uit te rollen.
  - path: scripts
    summary: Bevat hulpscripts voor onder andere releases, de gedeelde Compose-stack en controles.
  - path: services/hub
    summary: Bouwt het image van de startpagina.
  - path: .github/workflows
    summary: Draait in GitHub Actions de controles, de imagebouw en de releases.
  - path: srdp.toml
    summary: Is de centrale configuratie van het platform, zonder secrets.
---

# Deployment

<!-- lighthouse:begin architecture -->
| Unit | Description |
|---|---|
| [deploy](../../deploy) | Bevat de Compose-bestanden, de Helm-charts, de Flux-manifesten, de OpenTofu-code en de lijst met secrets. |
| [src/srdp/setup](../../src/srdp/setup) | Bereidt een omgeving voor met herhaalbare stappen voor databases, opslag, sleutels en het beheer van omgevingen. |
| [src/srdp/backup](../../src/srdp/backup) | Kopieert een Postgres-dump en de DuckLake-bestanden als één paar naar de back-upbucket. |
| [src/srdp/hub](../../src/srdp/hub) | Toont de startpagina met een overzicht van de onderdelen van het platform. |
| [config/traefik](../../config/traefik) | Stelt de routering, TLS en de limiet op inlogpogingen van Traefik in. |
| [config/haproxy](../../config/haproxy) | Beperkt via een socketproxy welke delen van de container-API Alloy kan lezen. |
| [config/prometheus](../../config/prometheus) | Stelt in welke doelen Prometheus uitleest. |
| [config/grafana](../../config/grafana) | Bevat de dashboards en databronnen van Grafana. |
| [config/loki](../../config/loki) | Stelt de logopslag van Loki in. |
| [config/alloy](../../config/alloy) | Laat Alloy de containerlogs verzamelen. |
| [Justfile](../../Justfile) | Bundelt de taken om het platform te bouwen, te starten en uit te rollen. |
| [scripts](../../scripts) | Bevat hulpscripts voor onder andere releases, de gedeelde Compose-stack en controles. |
| [services/hub](../../services/hub) | Bouwt het image van de startpagina. |
| [.github/workflows](../../.github/workflows) | Draait in GitHub Actions de controles, de imagebouw en de releases. |
| [srdp.toml](../../srdp.toml) | Is de centrale configuratie van het platform, zonder secrets. |
<!-- lighthouse:end architecture -->

## Wat het doet

Dit gebied zet het platform neer, op Docker Compose of op Kubernetes, met op beide dezelfde platformimages en dezelfde setupstap.
`srdp.toml` bevat de gedeelde instellingen, en de `Justfile` bevat de recepten.
[Deployment](../06-deployment.md) beschrijft de stappen per doel.

### Compose

`deploy/docker/docker-compose.yml` is de basis, en overlays voegen er onderdelen aan toe.
`just docker-up` bouwt en start de basis, `just platform-up` voegt de platformlaag en HR toe, en `just integration-up` ook de integratielaag.
De platformlaag staat in `deploy/docker/docker-compose.platform.yml`.
Zij vervangt het image van de API door `oeapi-api`, het image met de OEAPI-API, en regelt de login via het publieke loginadres.
Zij verhoogt ook het maximum aantal verbindingen van Postgres, en bevat OpenMetadata achter het profiel `openmetadata`.
De profielen `s3`, `iceberg` en `monitoring` zetten optionele diensten aan.
De demo-host draait dezelfde stack onder rootless Podman, met een eigen overlay als laatste.
`just demo-host-pentest` draait een pentest met Strix tegen die stack, en [Penetration Test](../security.md#penetration-test) beschrijft de opzet, de uitkomst en hoe je een run [naast de logs in Loki legt](../security.md#compare-a-run-with-the-logs).
Het recept bouwt een eigen sandbox uit `deploy/pentest/Dockerfile`, die poort 443 op zijn loopback doorgeeft aan Traefik op het netwerk `srdp-app`, en de stack zelf verandert daarvoor niet.
De modi `quick` en `deep` testen daarna ook de vondsten uit de concept-advisories van de repository opnieuw, en `resume <run>` zet een afgekapte scan voort in plaats van opnieuw te beginnen.

De demo-host heeft één stack, die alle worktrees delen.
Een aparte eigenaar-clone draait de stack, en een lease in een bestand bepaalt welke worktree haar mag wijzigen.
De main-checkout blijft zo op `main`, terwijl de eigenaar van commit wisselt.
De lease is een bestand, omdat elk commando van een agent een eigen proces is en een kale `flock` tussen twee commando's vervalt.
De stack draait alleen gecommitte code, zodat een bewijs altijd een commit noemt.
Elke uitrol maakt alle containers opnieuw aan, omdat Compose een gewijzigd bestand achter een bind-mount niet opmerkt.
[De stack delen](../demo/demo-host-runbook.md#de-stack-delen) bevat de commando's.

### Kubernetes

`deploy/kubernetes/srdp-chart` is de Helm-chart van het platform, en maakt ook de [NetworkPolicies tussen de pods](../security.md#connections-between-services).
Lagen van values-bestanden bepalen wat er aanstaat, bijvoorbeeld `values-platform.yaml` voor de platformlaag en `values-hr.yaml` voor HR.
In de chart voegt de platformlaag alleen het image en de instellingen van de OEAPI-API toe.
`just kind-up` en `just local-deploy` zetten de chart op een lokaal cluster.
Op Linux met rootless Podman kiezen de kind-recepten zelf een aanpassing voor `docker`, een eigen kind-config en een eigen kubeconfig, uit `deploy/kubernetes/rootless-podman`.
Het cluster luistert dan op poort 80 en 443 van `127.0.0.2`, zodat een Compose-stack op `127.0.0.1` kan blijven draaien.
Een eigen adres is gekozen boven een eigen poort, omdat ook het cluster uitgaat van poort 443 zonder poort in de URL en bij Compose [een hogere poort de login breekt](#bekende-valkuilen).
[Kind op rootless Podman](../07-troubleshooting.md#kind-create-cluster-fails-with-delegateyes-on-rootless-podman) beschrijft de bediening en de meting van het aantal sleutelringen.
De integratielaag heeft eigen charts, en [Integratie](integration.md) beschrijft wat die doen.
In pad C draait de integratielaag op een eigen cluster per omgeving, uit [ADR-0022](../adr/0022-integratiecluster-per-omgeving.md).
Daar is een lijst met toegestaan uitgaand verkeer de netwerkgrens, en in Postgres is de databaserol de grens.

### Clouds

OpenTofu maakt de infrastructuur, met een eigen map per cloud onder `deploy/opentofu`.

| Cloud | Stand | Bewijs |
|---|---|---|
| OVHcloud, pad B | Demo-omgeving op één beheerd cluster. | [ADR-0020](../adr/0020-ovhcloud-reference-deployment.md) |
| OVHcloud, pad C | Productieopzet met een project per omgeving. | [ADR-0021](../adr/0021-ovhcloud-production-deployment.md) |
| Scaleway | Stack voor testruns, met een live run op 24 en 27 december 2026. De testset gaf 14 van 14 groen voor het lakehouse, en met de integratielaag 20 groen en 3 overgeslagen. [ADR-0019](../adr/0019-scaleway-reference-deployment.md) koos Scaleway eerder als referentie en is vervangen door ADR-0020. | PR [#456](https://github.com/ceferonl/polder/pull/456) en [#652](https://github.com/ceferonl/polder/pull/652), [draaiboek](../demo/testrun-scaleway.md) |
| Azure | Stack voor testruns zonder eigen ADR, met een live run op 24 en 27 december 2026. De testset gaf 14 van 14 groen voor het lakehouse, en met de integratielaag 20 groen en 3 overgeslagen. | PR [#452](https://github.com/ceferonl/polder/pull/452) en [#657](https://github.com/ceferonl/polder/pull/657), [draaiboek](../demo/testrun-azure.md) |
| Developer platform | Alleen een vergelijking op papier. | [notitie van #343](../research/2026-12-24-vergelijking-developer-platform.md) |
| Exoscale, IONOS Cloud, Open Telekom Cloud en Vancis | Alleen een verkenning op papier, zonder testrun. | Verkenning van [Exoscale](../research/2026-12-24-verkenning-exoscale.md), [IONOS Cloud](../research/2026-12-24-verkenning-ionos-cloud.md), [Open Telekom Cloud](../research/2026-12-24-verkenning-open-telekom-cloud.md) en [Vancis](../research/2026-12-24-verkenning-vancis.md) |

[De vergelijking van de clouds](../research/2026-12-29-vergelijking-clouds.md) zet elke afwijking in de kern, in een deployment per provider of bij de instelling.
In pad C past Atlantis de omgeving toe vanuit een pull request, en een operator past de hub lokaal toe.
[Lakehouse op OVHcloud](../reference/ovhcloud-lakehouse.md) geeft de redenen achter het netwerk, de secrets, Atlantis en de ingang, met de metingen op dev.
De [netwerkproeven](../reference/ovhcloud-netwerkproeven.md) leggen uit waarom dev en demo één subnet delen.
[ADR-0018](../adr/0018-deployment-target-support.md) is een voorstel over de doelen zelf.
Compose is daarin geschikt voor ontwikkeling, evaluatie en productie op één vertrouwde host, en Kubernetes is de aanbeveling voor productie.

### Omgeving, regio en domein

De demo is één Compose-stack op één machine, met één container per dienst en met namen volgens [de regel voor `srdp`](../reference/srdp.md#waar-srdp-in-een-naam-blijft).
De databases van het platform delen één PostgreSQL (`srdp-postgres`), met 1 GB [gedeeld geheugen](../07-troubleshooting.md#an-asset-fails-with-could-not-resize-shared-memory-segment).
De HR-bron, Gravitee en OpenMetadata hebben elk een eigen PostgreSQL-container.
Pad C heeft managed PostgreSQL per omgeving ([#126](https://github.com/ceferonl/polder/issues/126)), voor back-up, herstel en minder gedeelde uitval.
Dev draait, en stage en prod staan in [#134](https://github.com/ceferonl/polder/issues/134).

Pad B en zijn testruns liepen in Gravelines (`GRA11`), met één zone.
De clusters van pad C staan in Roubaix (`RBX-A`), een regio met [één zone](https://docs.ovhcloud.com/en/guides/public-cloud/containers-orchestration/managed-kubernetes/datacenters-nodes-storage-flavors), en de uitval van een zone of datacenter is niet getest.
Parijs (`EU-WEST-PAR`) heeft drie zones, en in [een proef daar](../reference/eu-cloud-checks.md#zones-van-de-nodes) stonden de twee nodes van managed PostgreSQL met het plan Production in twee verschillende zones.
OpenTofu kan die spreiding met provider `ovh/ovh` 2.27.0 niet afdwingen.
Op pad C komt het domein uit `padc_zone` in de `Justfile`, en een zone en een DNS-sleutel per omgeving zijn getest in [#123](https://github.com/ceferonl/polder/issues/123).
De zone in `padc_zone` staat bij OVHcloud, en bij Antagonist, de partij van het domein erboven, wijzen twee NS-records haar toe aan `dns17.ovh.net` en `ns17.ovh.net`.
Die delegatie werkt sinds 25 december 2026 ([#171](https://github.com/ceferonl/polder/issues/171)): `dig NS` op de zone geeft beide nameservers.
Bij Antagonist moet de waarde van zo'n record op een punt eindigen.
Dev gebruikt de nieuwe hostnamen pas na het runbook [Pad C: change the domain](../06-deployment.md#pad-c-change-the-domain) ([#358](https://github.com/ceferonl/polder/issues/358)).
Het vorige testdomein wordt niet verlengd ([#425](https://github.com/ceferonl/polder/issues/425)).

### Images, code en beschikbaarheid

Images komen uit publieke registries, met onze eigen images, zoals `oeapi-api`, `hr-dashboard` en `platform-setup`, op `ghcr.io`, en in pad C horen daar de images van Dagster, marimo en de voorbeeldcode bij ([#672](https://github.com/ceferonl/polder/issues/672)).
Een beheerde Harbor daarnaast is alleen op papier vergeleken ([#439](https://github.com/ceferonl/polder/issues/439)).
Meer pods per dienst voor hoge beschikbaarheid zijn niet getest ([#411](https://github.com/ceferonl/polder/issues/411)).
De code staat op GitHub, en Lighthouse ondersteunt Forgejo nog niet, zoals [een spike in lighthouse](https://github.com/CorneeldH/lighthouse/issues/1123) beschrijft.

### Flux

In pad C en op Scaleway installeert Flux het platform.
Flux haalt de chart uit het register en de manifesten uit deze repository, en alle pins noemen dezelfde release, omdat de topicnamen in de chart en in de images zitten.
Elk cluster met Flux volgt precies één map onder `deploy/gitops/clusters`.
Flux controleert de handtekening van de chart voordat het die installeert.
Op het datacluster van pad C past de Kustomization `infra` eerst External Secrets toe, en `apps` daarna het platform uit `deploy/gitops/lakehouse`.
Het integratiecluster heeft ook `config` en `network`, en in dev `monitoring`.
Netwerkwaarden komen uit Secret Manager, omdat adressen niet in git staan.
In pad B installeren de `just prod-*`-recepten de chart met Helm, en installeert Flux alleen External Secrets.
Op Azure installeert `just azure-up` de chart met Helm.

### Startpagina en monitoring

`src/srdp/hub` maakt bij de start één pagina met links naar de onderdelen die aanstaan.
Monitoring is optioneel en bestaat onder meer uit Prometheus, Loki, Alloy en Grafana.
De bewaartijd is 7 dagen, en [een beheerder](access.md#rollen) ziet in de dashboards de API, het platform, de host en de logs [zonder tokens](../demo/demo-host-runbook.md#monitoring-van-het-platform).
De demo gebruikt Grafana omdat het Prometheus direct leest ([#147](https://github.com/ceferonl/polder/issues/147)).
Loki en Alloy komen ook van Grafana Labs, zijn open source onder AGPL en draaien op het platform zelf ([#377](https://github.com/ceferonl/polder/issues/377)).

Dev draait de monitoring sinds 25 december 2026, met een agent en node-exporter per cluster ([#378](https://github.com/ceferonl/polder/issues/378)).
Op de managed Postgres kan `avnadmin` de rol `pg_monitor` niet doorgeven, dus de exporter leest met [een rol zonder `pg_monitor`](../06-deployment.md#postgres-metrics-on-ovhcloud).
Het [endpoint voor Prometheus van de databasedienst van OVHcloud](https://docs.ovhcloud.com/en/guides/public-cloud/databases/service-metrics-with-prometheus.md) op poort 9273 is alleen uit de gids bekend en niet getest.

OVHcloud biedt geen flow logs, en de netwerkstromen van [Hubble](../reference/eu-cloud-checks.md#netwerkverkeer) in Cilium blijven zonder eigen export alleen in een buffer staan.
Het [access log van de objectopslag](../reference/eu-cloud-checks.md#access-log-van-de-objectopslag) werkte in een proef in `RBX`, noemt de dienst en geen persoon, en staat in onze code nog niet aan.
Het voorstel voor [de bewaartermijnen](../reference/eu-cloud-checks.md#bewaartermijn-van-logs) is 12 maanden voor auditlogs, 30 dagen voor applicatielogs en netwerkstromen, en 3 jaar voor een kopie bij een incident.

Er draait geen Alertmanager, en runs en checks staan in Dagster.
Op 25 december 2026 had het geheugen van de twee nodes van dev een mediaan van 72% en 80%, met een korte piek van 86% als Dagster-runs overlappen ([#577](https://github.com/ceferonl/polder/issues/577)).

### Back-up en herstel

`src/srdp/backup` kopieert elke nacht een Postgres-dump en de DuckLake-bestanden naar een andere bucket.
De taak bestaat alleen in de chart, staat standaard uit, en vraagt DuckLake op S3 en de meegeleverde Postgres.
De chart weigert deze kopie buiten het cluster bij Iceberg, en zonder die kopie gaat de dump van de chart bij verlies van het cluster mee verloren.
Het herstel is handwerk en staat in [Restore in an empty environment](../06-deployment.md#restore-in-an-empty-environment).
De [hersteltest](../reference/hersteltest.md) geeft de gemeten tijden en het dataverlies.

## Hoofdstromen

### De setupstap

1. `srdp-setup` controleert eerst de hele configuratie.
2. De stap maakt de databases en rollen, en zet de wachtwoorden op de ingestelde waarde.
3. Daarna zet hij de rechten op de catalogus, en maakt hij bij het formaat DuckLake de catalogustabellen.
4. Staat de Garage-stap aan, dan richt hij als laatste Garage in.

De stap draait bij elke uitrol en is herhaalbaar.
Met `manage_databases` uit maakt hij geen databases, rollen of rechten aan, en controleert hij of de databases bestaan.
De catalogustabellen van DuckLake maakt hij dan nog wel, als het wachtwoord van de eigenaar is ingesteld, en ook de Garage-stap draait dan nog, als die aanstaat.

### Een omgeving in pad C

1. `just padc-up <omgeving>` maakt met OpenTofu het cluster, en daarna de rest met Flux erbij.
2. Het recept vult de secrets in Secret Manager, en External Secrets haalt ze naar het cluster.
3. Met de router van de [operator-mesh](../11-operator-mesh.md) aan controleert het recept het hubproject, het gedeelde beheerproject op OVHcloud.
   Heeft dat project nog wijzigingen, dan stopt het recept voor een review.
4. Flux installeert de chart, en het recept richt daarna de login in, met het loginbeleid van Zitadel.

`just padc-down <omgeving>` ruimt in een vaste volgorde op:

1. Het recept stopt zolang het integratiecluster van de omgeving nog bestaat.
2. Het pauzeert Flux, zodat Flux niets terugzet.
3. Het verwijdert de Helm-releases, en wacht tot de load balancers en de DNS-records weg zijn.
4. Het verwijdert pas daarna external-dns, want dat ruimt de records op.
5. Het verwijdert de volumes en de laatste objecten van Flux.
6. Het kopieert en leegt de bucket van het lake, en opent de pull request voor het afbreken.

Na `just padc-down` kosten het cluster, de gateway, de load balancer en Postgres nog geld tot de apply van die pull request.
[Opbouwen en afbreken](../reference/ovhcloud-lakehouse.md#opbouwen-en-afbreken) geeft de reden per stap.

### Een omgeving afbreken via Atlantis

1. De pull request voegt het bestand `DESTROY` toe aan de map van de omgeving.
2. Na een groene CI plaatst de workflow `Atlantis plan` het plan-commando.
   Atlantis maakt door het bestand een destroy-plan en toont de samenvatting in de pull request.
   De planbewaking heeft dat plan dan nog niet gecontroleerd.
3. Een comment start de apply, en voor prod moet die van een goedkeurder uit de vaste lijst komen.
   De planbewaking controleert het opgeslagen plan vlak voor `tofu apply`, en stopt de apply bij een overtreding.
4. Merge de eerste pull request na de apply en vóór de tweede.
5. Een tweede pull request verwijdert `DESTROY`, en tot die tijd weigert `just padc-up` de omgeving.

[Destroy through Atlantis](../06-deployment.md#destroy-through-atlantis) beschrijft de stappen.

### De nachtelijke back-up

1. De taak neemt het bestandsslot dat ook het onderhoud van het lake gebruikt, zodat die twee niet tegelijk draaien.
2. Zij maakt de dump, uploadt die, en kopieert de DuckLake-bestanden met de leessleutel.
3. Zij vergelijkt de groottes en schrijft als laatste `manifest.json`.

Een map zonder manifest is geen bruikbare back-up.

## Invarianten

- In Compose heeft elke service zonder `build` uit het basisbestand standaard een image met een vaste digest, en koppelt geen service `deploy/docker` als geheel aan: `tests/deploy/test_chart.py:test_every_compose_image_is_pinned_by_digest` en `tests/deploy/test_compose_demo_host.py:test_no_service_mounts_the_compose_folder`.
- De chart rendert geen secret van het platform zelf, met de basiswaarden, de lokale waarden en een externe Postgres: `tests/deploy/test_chart.py:test_chart_renders_no_platform_secret`.
- marimo accepteert op Compose en in de chart alleen een WebSocket van zijn publieke adres: `tests/deploy/test_compose.py:test_marimo_accepts_its_public_origin` en `tests/deploy/test_chart.py:test_marimo_accepts_its_public_origin`.
- Een nieuwe versie van een ConfigMap uit een chart herstart elke pod die hem leest, behalve [de code locations van Dagster](../06-deployment.md#configuration-changes): `tests/deploy/test_chart_restarts.py:test_changed_config_restarts_its_readers`.
- De setupstap ontneemt `PUBLIC` het recht om met de catalogusdatabase te verbinden, en geeft dat recht aan de schrijfrol en de leesrol: `tests/setup/test_bootstrap.py:test_only_the_target_roles_may_connect`.
- De back-up maakt eerst de dump, dan de kopie van het lake en als laatste het manifest: `tests/backup/test_job.py:test_order_is_dump_then_lake_then_manifest`.
- Een plan in Atlantis laadt alleen het bestand met de sleutels van het plan-account: `tests/deploy/test_padc_scripts.py:test_padc_tofu_loads_own_account`.
  De installatie geeft de sleutelbestanden van plan en apply modus 600 en elk een eigen gebruiker, volgens `deploy/opentofu/ovhcloud/lakehouse/hub/tests/atlantis.tftest.hcl`, run `atlantis_env_files_per_server`.
- Zonder het markeerbestand `DESTROY` stopt Atlantis de apply van een plan dat opslag verwijdert: `tests/deploy/test_padc_scripts.py:test_padc_tofu_storage_guard_without_marker` en `tests/setup/test_plan_guard.py:test_storage_delete_stops`.
  Zonder `DESTROY` stopt de planbewaking ook het verwijderen of vervangen van het cluster, de load balancer, het privénetwerk, het subnet, de managed Postgres, zijn databases en buckets: `tests/setup/test_plan_guard.py:test_protected_type_delete_stops`.
- Atlantis stopt de apply van een destroy-plan dat een secret uit Secret Manager verwijdert: `tests/deploy/test_padc_scripts.py:test_padc_tofu_destroy_stops_secret_delete` en `tests/setup/test_plan_guard.py:test_destroy_stops_secret_delete`.
- Een destroy van prod vraagt een goedkeurder uit de vaste lijst: `tests/deploy/test_padc_scripts.py:test_padc_run_prod_destroy_needs_approver`.
- Elke namespace van het integratiecluster weigert standaard uitgaand verkeer, behalve `flux-system` en `external-secrets`: `tests/deploy/test_gitops.py:test_every_namespace_denies_egress`.
- De operatorroutes van de chart staan in pad C alleen op de private Traefik: `tests/deploy/test_gitops.py:test_leaf_chart_ops_routes_private`.
- Flux installeert de platformchart alleen met een geldige handtekening van de releaseworkflow: `tests/deploy/test_gitops.py:test_srdp_chart_verifies_cosign`.
- Een tweede worktree krijgt exitcode 75 zolang een ander de demostack houdt: `tests/deploy/test_demo_host_stack.py:test_second_worktree_gets_exit_75`.
- De docs bevatten geen IPv4-adres, home-pad, e-mailadres of accountnummer, op benoemde uitzonderingen en `docs/specs` en `docs/research` na: `tests/docs/test_docs_patterns.py:test_docs_hold_no_sensitive_pattern`.

## Waar je begint met lezen

- `Justfile` bevat alle recepten, en `just` zonder argument toont ze.
- `srdp.toml` bevat het domein, het register en de databases.
- `deploy/secrets.toml` noemt elk secret dat een omgeving nodig heeft.
- `deploy/docker/docker-compose.yml` en `deploy/kubernetes/srdp-chart` beschrijven dezelfde diensten voor de twee doelen.
- `deploy/gitops/README.md` legt de opbouw van de Flux-manifesten uit.
- `src/srdp/setup/bootstrap.py` maakt de databases en rollen.
- `docs/reference/ovhcloud-lakehouse.md` legt uit waarom pad C zo in elkaar zit.
- `src/srdp/setup/plan_guard.py` weigert een gevaarlijk plan van OpenTofu.
- `scripts/demo_host_stack.py` regelt de lease en de eigenaar-clone van de demo-host.

## Afgewezen aanpakken

- [ADR-0018](../adr/0018-deployment-target-support.md) wijst volledige gelijkheid tussen Compose en Kubernetes af, omdat Compose geen netwerkbeleid, RBAC of toelatingscontrole kan afdwingen.
  Het voorstel wijst ook Compose voor alleen ontwikkeling af, omdat productie op één host dan vervalt.
- [ADR-0021](../adr/0021-ovhcloud-production-deployment.md) wees een zelfbeheerd cluster af, omdat het beheer van etcd en de upgrades dan bij het team komt.
  Eén project met drie VLAN's viel af, omdat een sleutel van dev dan productie kan wijzigen.
- Een eigen cluster voor pad B viel af, net als een privénetwerk voor een demo, om de redenen in [ADR-0020](../adr/0020-ovhcloud-reference-deployment.md).
- Eén OpenTofu-stack voor pad B en zijn state-bucket kan niet, omdat een state-bucket niet in zijn eigen state kan staan, dus de bucket komt uit `bootstrap`.
- Een reservering van de demostack in de controller viel af, omdat interactieve sessies daar buiten vallen en de stack dan bezet is van het plan tot het einde.
- Een Compose-project per worktree viel af, omdat de container- en volumenamen en poort 80 en 443 vastliggen, en elke stack dan een eigen Zitadel met eigen redirect-URI's vraagt.
- Een gedeelde checkout voor plan en apply in Atlantis viel af, want code uit een plan kan daar een git-hook neerzetten die daarna als `atlantis` draait, en `.git` kan een token bevatten.
- Een VM per account geeft de sterkste grens, maar viel af, omdat zij twee extra VM's per server kost en een tweede pad voor de planbestanden vraagt.
- Een aparte workflow voor het afbreken viel af, omdat een pull request dan [twee signalen voor één bedoeling](../reference/ovhcloud-lakehouse.md#afbreken-met-een-markeerbestand) bevat.
- Een mesh-router die zelf naar de operatorroute doorstuurt, viel af, omdat [elke nieuwe node](../reference/ovhcloud-lakehouse.md#tijdelijke-operatorroute-van-dev) dan een nieuwe router vraagt.

## Bekende valkuilen

- Bij een upgrade van Zitadel op Kubernetes kan niemand inloggen tot de Job `srdp-zitadel-setup` klaar is, en teruggaan vraagt een back-up van Postgres van vóór de upgrade.
- `docker compose down -v` [verwijdert alle data](../07-troubleshooting.md#zitadel-project-and-apps-missing-after-a-restart-docker-compose).
- Een fout wachtwoord van een databaserol herstel je met [een nieuwe uitrol](../07-troubleshooting.md#dagster-or-zitadel-fails-with-password-authentication-failed), en nooit door het volume te verwijderen.
- Compose en kind gebruiken allebei [poort 80 en 443](../07-troubleshooting.md#kind-create-cluster-fails-with-port-is-already-allocated).
- Een load balancer of een bucket met objecten [houdt `tofu destroy` tegen](../07-troubleshooting.md#load-balancer-or-bucket-blocks-tofu-destroy).
- De status Ready van de HelmRelease zegt niet dat de pods draaien, want Flux wacht daar niet op.
- De back-up [bevat geen Secrets](../06-deployment.md#what-the-backup-does-not-hold), en de Compose-stack heeft geen back-up.
- De Compose-stack gaat overal uit van poort 443 zonder poort in de URL, dus een hogere poort breekt de login, en de [hostvoorwaarden](../demo/demo-host-runbook.md#hostvoorwaarden) regelen die poort onder rootless Podman.
- Maak het Secret `srdp-valkey` vóór een upgrade naar de chart met [de sessieopslag](../06-deployment.md#upgrade-to-the-session-store), want zonder dat Secret starten de nieuwe pods van de login niet.
- De volumes van de demo-host zijn gedeeld, dus een reset wist de demodata voor iedereen, en een nieuwe versie kan een database blijvend migreren.
- Een nieuwe naam kan een cloudresource [vervangen](../reference/ovhcloud-lakehouse.md#namen-wijzigen), zoals een bucket of een S3-gebruiker, dus volg voor elke hernoeming het [runbook](../06-deployment.md#pad-c-rename-a-cloud-resource).
- Na een nodewissel in pad C krijgt een nieuwe node pas verkeer na [een nieuwe apply](../06-deployment.md#pad-c-public-load-balancer).
- `gitleaks dir` geeft exit 0 op een pad dat niet bestaat, dus `scripts/check_docs_patterns.py` controleert elk pad zelf.
