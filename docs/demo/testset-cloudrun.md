# Testset voor een cloudrun

## Doel

Deze pagina beschrijft één testset voor de testruns van pad G (#345 tot en met #350).
Elke run gebruikt dezelfde controles, zodat de uitkomst per omgeving vergelijkbaar is.
De set kent twee profielen.
Het profiel `lakehouse` dekt het lakehouse met zijn API, login en lineage.
Het profiel `integratie` dekt daarnaast de CDC-keten, Kafka, UC3, SOAP en de gateway.

## Het commando

Draai een profiel met het recept `testset`.

```bash
just testset <domein> lakehouse
just testset <domein> integratie
```

Het recept heeft vier argumenten.

| Argument | Betekenis |
|---|---|
| `domein` | Het basisdomein van de omgeving, bijvoorbeeld het domein waaronder `api.<domein>` en `auth.<domein>` draaien. |
| `profiel` | `lakehouse` of `integratie`. |
| `target` | `compose` (standaard) of `kubernetes`. Het target bepaalt hoe de set de containers bereikt. |
| `ca` | Pad naar een CA-bestand. Laat het leeg om de systeemcertificaten te gebruiken. |

Op een cloud blijft `ca` leeg, omdat het certificaat publiek is.
Voor een mkcert-omgeving, zoals de demo-host, geef je het bestand `rootCA.pem` mee.
Het recept stopt met code 2 bij een onbekend profiel, een onbekend target of een `ca`-bestand dat niet bestaat.

Het profiel `integratie` draait na de pytest-run ook het SOAP-geval `valid`.
Op target `kubernetes` slaat het recept die stap over en schrijft het de regel `NOT RUN: SOAP case valid, the recipe of the environment sends it`.
Het recept van de omgeving stuurt dan zelf het SOAP-bericht, zoals `just azure-testset integratie` of `just scaleway-testset integratie`.

Op de demo-host draai je het recept via `demo-host-run`.
Het runbook beschrijft dat in de sectie "Testset voor een cloudrun" van `docs/demo/demo-host-runbook.md`.

## Invoer van een cloudrun

Naast het domein leest de set vijf instellingen.

- `SRDP_PROJECT_ID` is het Zitadel-project-ID.
  Zonder deze variabele leest de set `deploy/docker/.env`.
- `DEMO_CLIENTS_FILE` is het bestand met de client-ID en het secret van beide serviceaccounts.
  Zonder deze variabele leest de set het bestand `~/.config/platform/zitadel-service-accounts.secrets`.
- `SRDP_TESTSET_NAMESPACE` is de namespace van de SRDP-release op target `kubernetes`.
  De standaardwaarde is `srdp`.
- `KUBECONFIG` wijst `kubectl` op target `kubernetes` naar het cluster.
  Zonder deze variabele gebruikt `kubectl` zijn eigen standaardbestand.
- `SRDP_TESTSET_GATEWAY_URL` is het adres van een gateway zonder publieke host, zoals een lokale port-forward.
  Zonder deze variabele gebruikt de set `https://gateway.<domein>`.
  Met deze variabele slaat `test_tls_certificate_valid_integration` zich over.

Op een cloud zet je deze instellingen voor de omgeving van die run.
De bron staat in `e2e/oeapi.py` en `e2e/targets.py`.

## Profiel lakehouse

De set draait eerst de stappen 0 tot en met 5 van het demoscript (`e2e/test_demo.py`) en daarna de controles van `e2e/test_cloudrun.py`.

| Onderdeel | Controle | Commando | Op een cloud |
|---|---|---|---|
| HR-bron en dlt naar `bronze` | `test_step_1_init`, `test_step_2_mutate` | `just testset <domein> lakehouse` | ja |
| `silver` | `test_step_2_mutate` | `just testset <domein> lakehouse` | ja |
| `gold` | `test_step_2_mutate`, `test_step_4_fix_bad` | `just testset <domein> lakehouse` | ja |
| `platinum` | `test_step_1_init`, `test_step_2_mutate` | `just testset <domein> lakehouse` | ja |
| `quarantine` | `test_step_3_inject_bad`, `test_step_4_fix_bad` | `just testset <domein> lakehouse` | ja |
| Lees- en schrijfrol | `test_app_cannot_write` | `just testset <domein> lakehouse` | ja |
| Lineage | `test_lineage_in_marquez` | `just testset <domein> lakehouse` | ja |
| TLS van `api`, `auth`, `dagster` en `marquez` | `test_tls_certificate_valid` | `just testset <domein> lakehouse` | ja |
| Login | `test_login_redirects_to_zitadel`, `test_oidc_issuer_is_auth_host` | `just testset <domein> lakehouse` | ja. De login met Entra blijft handmatig (#28). |
| OEAPI met 401, 403 en de v6-schema's | `test_step_5_access` | `just testset <domein> lakehouse` | ja |

Op target `kubernetes` bereikt de set de containers via `kubectl` in plaats van `docker`.
Die weg is live getest op Azure ([uitkomst](testrun-azure.md#uitkomst-van-de-testrun-van-24-december-2026)).
De chart zet `CHECK_GRAPHQL_URL` voor `hr` op de Dagster-webserver in de eigen namespace, zodat de set de GraphQL-API van Dagster bereikt.
`values-hr.yaml` opent die verbinding met `networkPolicies.codeLocationsToDagster`, en `values-padc.yaml` sluit haar weer.
Azure en Scaleway laden `values-padc.yaml` ook en openen de verbinding daarna in hun eigen waarden, in `values-azure.yaml` en in `deploy/gitops/clusters/scaleway/lakehouse/apps/srdp-values.yaml`.
Op OVHcloud komt alleen de privé-Traefik bij de webserver (`deploy/gitops/lakehouse/ovhcloud/traefik-private/networkpolicy.yaml`).
Daar bereikt de set de GraphQL-API niet, dus target `kubernetes` wordt daar niet groen.
Op 29 december 2026 draaide het profiel `lakehouse` op OVHcloud dev met chart `0.1.0-rc.18` ([#672](https://github.com/ceferonl/polder/issues/672)).
Een lokaal hulpscript voerde de GraphQL-aanroepen toen uit in de pod van de webserver, en de NetworkPolicy bleef ongewijzigd.
Van de 14 tests slaagden er 13.
`test_lineage_in_marquez` faalde, omdat Marquez op dev 85 seconden nodig had voor de lijst met jobs en de check 30 seconden wacht ([#697](https://github.com/ceferonl/polder/issues/697)).
Met een wachttijd van 170 seconden vond dezelfde check alle 17 jobs en alle 17 datasets.
Op Azure draait `just azure-testset` het profiel `lakehouse`.
De eerste live run was op 24 december 2026 (#401), en daar was de hele set groen.
Het [draaiboek voor Azure](testrun-azure.md) beschrijft de hele run, ook met het profiel `integratie`.
De standaardwaarden van regio en groottes staan in `deploy/opentofu/azure/variables.tf`.
Weigert Azure een regio of een grootte, zet dan `TF_VAR_location`, `TF_VAR_node_vm_size` of `TF_VAR_postgres_sku_name` in het bestand met instellingen.
Op Scaleway draait `just scaleway-testset` het profiel `lakehouse`.
Dat recept is alleen offline getest.
De set zelf was daar op 24 december 2026 groen met het recept `testset` ([uitkomst](testrun-scaleway.md#uitkomst-van-de-testrun-van-24-december-2026)).
Het [draaiboek voor Scaleway](testrun-scaleway.md) beschrijft de hele run, ook met het profiel `integratie`.

## Profiel integratie

Dit profiel draait alle controles van het profiel `lakehouse` en daarnaast de volgende.
Op Azure draait `just azure-testset integratie` dit profiel.
Op Scaleway draait `just scaleway-testset integratie` dit profiel.
Beide recepten openen een port-forward naar de gateway en zetten `SRDP_TESTSET_GATEWAY_URL`.
Op 27 december 2026 was het profiel live groen op Azure ([uitkomst](testrun-azure.md#uitkomst-van-de-testrun-van-27-december-2026)) en op Scaleway ([uitkomst](testrun-scaleway.md#uitkomst-van-de-testrun-van-27-december-2026)).

| Onderdeel | Controle | Commando | Op een cloud |
|---|---|---|---|
| CDC tot gold | `test_step_6_cdc`, `test_cdc_chain_present` | `just testset <domein> integratie` | ja |
| ODS | `test_ods_matches_gold` | `just testset <domein> integratie` | ja |
| Kafka-toegang | `test_kafka_access_rules`, gelijk aan `just check-kafka-access` | `just testset <domein> integratie` | Ja, op Azure en Scaleway. Op OVHcloud vanaf een release met #552, en dan zonder de groepscontrole. |
| UC3 door Camel | `test_uc3_delivery_lineage` | `just testset <domein> integratie` | ja |
| SOAP | geen pytest-test | `just soap-send valid` met Compose, `just azure-testset integratie` op Azure, `just scaleway-testset integratie` op Scaleway | Ja, via het recept van de omgeving. Dat start een Job met de soap-stub en controleert of er een nieuw bericht op `hr.contract.changed` staat. |
| Gateway | `test_gateway_serves_oeapi_v2` | `just testset <domein> integratie` | ja |
| TLS van `gateway` en `portal` | `test_tls_certificate_valid_integration` | `just testset <domein> integratie` | Alleen met een publieke gateway. Met `SRDP_TESTSET_GATEWAY_URL` slaat de controle zich over, en een publieke route volgt in #444. |
| Login op de portal | `test_portal_asks_for_the_login` | `just testset <domein> integratie` | Alleen met een publieke gateway, zoals de TLS-controle hierboven. |
| Antwoord van de gateway op een pad met een `/` aan het eind | `test_gateway_gives_no_redirect` | `just testset <domein> integratie` | ja |
| Monitoring | `test_gateway_metrics_in_prometheus` | `just testset <domein> integratie` | Alleen met Compose. De controle vraagt Prometheus met een curl-container op het netwerk `srdp-monitoring`. Op target `kubernetes` slaat ze zich over. |

De controle op Kafka-toegang heeft twee varianten.

- Met Compose draait de controle in de event listener, met SASL.
  De derde controle logt in met een fout wachtwoord.
- Op target `kubernetes` draait de controle in een Job, met mTLS en het certificaat van `subscriber`.
  De derde controle biedt een vervalst certificaat van een vreemde CA aan.

De Job verdwijnt na afloop.
De recepten `azure-integration-up` en `scaleway-integration-up` maken het Secret `kafka-subscriber` in de namespace van de release.
De Job gebruikt het image van `hr`, dus dat image moet uit een release met #516 komen.
`azure_platform_version` en `scaleway_platform_version` staan nu op `0.1.0-rc.24`, en die release voldoet.
De controlemodule is tegen een lokale broker gedraaid.
De Job slaagde op 27 december 2026 live op Azure (#523) en op Scaleway (#541).

Het profiel `integratie` op target `kubernetes` heeft het Secret `kafka-subscriber` nodig.
Op OVHcloud synchroniseert `just padd-kafka-up dev` dat Secret, samen met de andere Kafka-Secrets.
OpenTofu maakt daar de gebruiker `subscriber`, met alleen `read` op `lakehouse.gold.materialized`.
Het certificaat gaat via OKMS en External Secrets naar de namespace van de release.
Op 25 december 2026 zijn de drie controles op dev op OVHcloud gemeten, met chart en image `0.1.0-rc.14`.
De [meting op #552](https://github.com/ceferonl/polder/issues/552#issuecomment-8076569865) geeft deze uitkomsten.

- `subscriber_cannot_publish` is groen.
- `foreign_group_is_denied` is rood, want een vreemde consumer group las een bericht.
- `foreign_certificate_is_denied` is groen.

De meting draaide de Job los.
`just testset <domein> integratie` als geheel heeft niet op OVHcloud gedraaid.

De beheerde Kafka krijgt alleen ACL's op topics.
Bij een [eerdere meting](../research/2026-12-23-managed-kafka-ovhcloud.md) was de ACL `readwrite` op een topic genoeg voor de consumer groups van elke client.
Op 25 december 2026 las `subscriber`, met alleen `read`, een bericht met een vreemde consumer group.
Op OVHcloud kan dus elke client met leesrecht op een topic elke consumer group gebruiken.
Daarom is de Job op OVHcloud ingesteld om alleen `foreign_group_is_denied` over te slaan.
De ConfigMap `kafka-access-check` in `deploy/gitops/lakehouse/ovhcloud/` zet daarvoor de variabele `GOLD_EVENTS_SKIP_FOREIGN_GROUP_CHECK` aan.
De variabele staat standaard uit.
De uitvoer van de testset meldt de overgeslagen controle met een regel die begint met `NOT RUN: SKIP foreign_group_is_denied`.
Het overslaan neemt de zwakte van dit platform niet weg.

Release `0.1.0-rc.15` is de eerste met deze instelling.
Met een oudere release blijft de controle op OVHcloud rood en stopt de testset daar.
De overgeslagen controle is alleen offline getest.

## Controle op uitloggen

Het recept `logout-check` controleert in een echte browser dat uitloggen de sessie beëindigt.
Het staat los van de testset, dus draai het apart.

```bash
just logout-check <env>
```

`<env>` is `demo-host` (standaard, ook voor kind), `dev`, `stage` of `prod`.
Op de demo-host draai je `just demo-host-run logout-check`.

Het recept logt in als `demo-viewer`.

- Voor `demo-host` leest het de login uit `~/.config/platform/demo-viewer.secrets`.
- Voor `dev`, `stage` en `prod` leest het de login uit `~/.config/platform/padc-<env>/demo-viewer.secrets`.
- Zet je `LOGOUT_CHECK_VIEWER_FILE`, dan leest het recept dat bestand.

Op kind werkt het bestand van `demo-host` alleen als kind het account `demo-viewer` met hetzelfde wachtwoord heeft.
Anders zet je `LOGOUT_CHECK_VIEWER_FILE` op een bestand met de login van kind.

Het bestand heeft de keys `VIEWER_LOGIN_NAME` en `VIEWER_PASSWORD` en mode 600.
Op de demo-host maakt `just demo-host-run demo-record-viewer` het account en het bestand.
Nog geen recept maakt dat account op een omgeving van pad C.
Maak het account en het bestand daar dus eerst zelf.

De controle met een Entra-account blijft handmatig.
Het recept is op 2027-01-01 getest met Compose op de demo-host en met een verse uitrol van de chart op kind, met een account met een wachtwoord.
Een upgrade van een bestaande release van de chart, OVHcloud en een login via Entra zijn niet getest.

## Demo-video van de run

Maak van elke testrun op een cloud een demo-video.
Zonder video is de testrun niet af.
Na de afbraak is er niets meer om op te nemen.

1. Draai eerst de testset.
2. Lees de skill `demo-video` in [cedanl/.github](https://github.com/cedanl/.github/tree/main/.claude/skills/demo-video).
3. Neem de draaiende omgeving op volgens die skill.
4. Controleer de video beeld voor beeld op gegevens die niet naar buiten mogen.
5. Bewaar de video buiten git.
6. Breek daarna pas de omgeving af.

Op deze punten wijkt een testrun af van de skill.

- **Data:** neem de echte omgeving op en gebruik geen mockdata, want de data is al synthetisch.
- **Privacy:** toon geen secret, IP-adres, e-mailadres, account-ID of bedrag, ook niet in de ondertitels.
- **Ondertitels:** lever een los `.srt`-bestand in het Nederlands met dezelfde naam als de video, en brand ze niet in het beeld.
- **Leesbaarheid:** een ondertitel heeft hooguit 2 regels van 42 tekens en hooguit 17 tekens per seconde, en staat 1 tot 7 seconden in beeld.
- **Spreeksnelheid:** reken met 2,5 woorden per seconde en laat elke stap een halve seconde langer staan dan zijn zin duurt.
- **Stem:** een stem hoeft niet, want de ondertitels zijn het script voor een stem die later komt.
- **AI-icoon:** het [EU-icoon "AI"](https://digital-strategy.ec.europa.eu/en/policies/eu-icons-labelling-ai-generated-content) met de tekst "Gemaakt met AI" staat de hele video rechtsboven in het beeld.
- **Publiceren:** publiceer de video alleen als de maintainer daarom vraagt, als prerelease met een tag in de vorm `demo-opname-<datum>-<tijd>`.

Een lange zin met lange woorden duurt langer dan het aantal woorden zegt.
Reken daarom ook met 13 tekens per seconde en neem het hoogste van de twee.

Noem in de pull request van de run de bestandsnaam en de duur van de video, de duur per ondertitel, en een beeld van het begin, het midden en het einde.

## Een rode controle zonder uitvoer

Met Compose toont een rode `test_lineage_in_marquez`, `test_kafka_access_rules` of `test_uc3_delivery_lineage` geen uitvoer van de controle.
Draai dan het recept van die controle om de oorzaak te zien.

```bash
just demo-host-run check-lineage
just demo-host-run check-kafka-access
just demo-host-run check-uc3
```

Op een andere Compose-host draai je hetzelfde recept zonder `demo-host-run`.
Deze recepten werken alleen met Compose.

Op target `kubernetes` toont `test_kafka_access_rules` wel het log van de Job.
Stopt de Job op haar tijdslimiet van 180 seconden, dan toont de test alleen de reden.
De pod is dan weg.
Draai in dat geval `kubectl get events --namespace <namespace>` met de namespace van de release.

## Wat de set wist

De set draait stap 0 van het demoscript (`test_step_0_reset`).
Die stap wist de demodata uit het lakehouse.
Draai de set daarom nooit tegen een omgeving met echte data.
