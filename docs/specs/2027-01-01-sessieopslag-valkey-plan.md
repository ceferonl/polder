# Uitloggen beëindigt de sessie, met Valkey: bouwplan

> **Voor agents:** gebruik `superpowers:subagent-driven-development` of `superpowers:executing-plans` om dit plan taak voor taak uit te voeren.
> De stappen hebben een selectievakje (`- [ ]`) om de voortgang bij te houden.

**Doel:** uitloggen op de startpagina maakt elke kopie van de cookie ongeldig en beëindigt de sessie bij Zitadel, in Compose en in de chart.

**Opzet:** oauth2-proxy bewaart sessies in Valkey en roept bij `/oauth2/sign_out` zelf `end_session` van Zitadel aan.
Traefik krijgt een route voor de afmeldpagina van Zitadel, en de startpagina krijgt een knop.
Een controle in een echte browser bewijst het gedrag op een draaiende stack.

**Techniek:** oauth2-proxy 7.15.6, subchart oauth2-proxy 9.0.0, Zitadel 4.23.2, Valkey 9.2.2, Traefik, Helm, Playwright.

**Ontwerp:** [2027-01-01-sessieopslag-valkey-design.md](2027-01-01-sessieopslag-valkey-design.md)

## Voorwaarden voor de start

- #677 staat op `main`. Controleer dat `deploy/kubernetes/srdp-chart/templates/networkpolicies.yaml` op `origin/main` bestaat.
- Haal daarna `origin/main` binnen met `git merge` en draai `just chart-deps`.
- De lokale branch `proef-sessieopslag-valkey` is alleen een bron om uit over te nemen en wordt niet gemerged.

## Vaste afspraken

- Image in Compose en chart: `docker.io/valkey/valkey:9.2.2-alpine@sha256:63acba13b60aa26caba528dd1db935fc635607daf043cd49f76162187059784c`.
- Argumenten van Valkey: `valkey-server --save "" --appendonly no --maxmemory 64mb --maxmemory-policy volatile-ttl --requirepass <wachtwoord>`.
- Secret `srdp-valkey`, sleutel `password`, formaat `alnum:32`. In `.env` heet hij `VALKEY_PASSWORD`.
- Afmeldadres: `https://auth.<domein>/oidc/v1/end_session?id_token_hint={id_token}`.
- De sessieduur blijft 12 uur (`cookie-expire`).
- Alleen oauth2-proxy bereikt Valkey, en alleen oauth2-proxy en Valkey krijgen het wachtwoord.
- Geen token, cookiewaarde of wachtwoord in uitvoer, log, commit of PR.
- De gedeelde stack op de demo-host wijzigt alleen via de recepten `demo-host-*`.
- Draai één pytest-run tegelijk, en een grote run met `-n auto`.

## Aandachtspunten voor de review

1. **Al verlopen sessie:** iemand klikt op *Uitloggen* terwijl de sessie van oauth2-proxy al weg is. De browser komt dan weer op de startpagina en een tweede klik logt uit. Taak 4 legt dit vast.
2. **Veel gebruikers tegelijk terug na een herstart van Valkey:** niemand hoort HTTP 429 te krijgen. Taak 1 test de routes en taak 4 de golf.
3. **Foutmelding met het ID-token:** bij een verbindingsfout schrijft oauth2-proxy de hele URL in zijn log. Loki hoort het token niet te bevatten. Taak 1 test het masker.
4. **Geheugen vol:** nieuwe logins horen te blijven werken, en de sessie die het eerst afloopt vervalt. Taak 4 meet hoeveel sessies in 64 MB passen.
5. **Secret ontbreekt bij een upgrade:** dan start de login niet. Taak 2 levert het Secret op elk doel, en taak 5 beschrijft de volgorde.

## Bestanden

| Bestand | Verantwoordelijk voor |
|---|---|
| `deploy/docker/docker-compose.yml`, `deploy/docker/.env.example` | Valkey en de instellingen van oauth2-proxy in Compose |
| `deploy/secrets.toml` | het nieuwe Secret, voor alle doelen |
| `config/traefik/dynamic/srdp.yml` | de route `/logout/done` in Compose |
| `deploy/kubernetes/srdp-chart/templates/valkey.yaml` (nieuw) | Deployment en Service van Valkey |
| `deploy/kubernetes/srdp-chart/values.yaml` | image, limieten en de instellingen van de subchart |
| `deploy/kubernetes/srdp-chart/templates/{zitadel-ingressroute,networkpolicies}.yaml` | de route en de toegang in de chart |
| `deploy/gitops/lakehouse/{ovhcloud,scaleway}/externalsecrets.yaml`, `deploy/kubernetes/azure/externalsecrets.yaml`, `deploy/opentofu/azure/keyvault-secrets.json` | het Secret op de clouds |
| `src/srdp/hub/page.html.j2` | de knop |
| `e2e/logout_check.py` (nieuw), `Justfile` | de controle op een draaiende stack |
| `tests/deploy/test_logout.py` (nieuw) | de eisen die voor Compose en chart gelijk zijn |

---

### Taak 1: Compose

**Bestanden:**
- Wijzigen: `deploy/docker/docker-compose.yml`, `deploy/docker/.env.example`, `deploy/secrets.toml`, `config/traefik/dynamic/srdp.yml`
- Testen: `tests/deploy/test_logout.py` (nieuw), `tests/deploy/test_login_rate_limit.py`, `tests/deploy/test_compose_monitoring.py`

**Levert:** dienst `valkey` op poort 6379, netwerk `sessions`, variabele `VALKEY_PASSWORD`, Secret `srdp-valkey`/`password`, router en middleware `zitadel-logout-done`.

- [ ] **Stap 1: schrijf de falende tests in `tests/deploy/test_logout.py`**

```python
LOGOUT_URL = "https://auth.{domain}/oidc/v1/end_session?id_token_hint={{id_token}}"
COMPOSE_DOMAIN = "${SRDP_DOMAIN:?set it in srdp.toml, use just docker-up}"


def test_compose_sessions_live_in_valkey() -> None:
    proxy = compose_services()["oauth2-proxy"]
    env = proxy["environment"]
    assert env["OAUTH2_PROXY_SESSION_STORE_TYPE"] == "redis"
    assert env["OAUTH2_PROXY_REDIS_CONNECTION_URL"] == "redis://valkey:6379"
    assert proxy["depends_on"]["valkey"] == {"condition": "service_healthy"}


def test_compose_sign_out_ends_zitadel_session() -> None:
    command = compose_services()["oauth2-proxy"]["command"]
    assert f"--backend-logout-url={LOGOUT_URL.format(domain=COMPOSE_DOMAIN)}" in command


def test_compose_only_the_proxy_reaches_valkey() -> None:
    members = {name for name, s in compose_services().items() if "sessions" in s.get("networks", [])}
    assert members == {"oauth2-proxy", "valkey"}
    assert compose_services()["valkey"]["networks"] == ["sessions"]
    assert compose_file()["networks"]["sessions"] == {"name": "srdp-sessions", "internal": True}


def test_compose_only_two_services_get_the_password() -> None:
    holders = {name for name, s in compose_services().items() if "VALKEY_PASSWORD" in json.dumps(s)}
    assert holders == {"oauth2-proxy", "valkey"}


def test_compose_valkey_keeps_nothing() -> None:
    valkey = compose_services()["valkey"]
    assert valkey["command"][:9] == [
        "valkey-server", "--save", "", "--appendonly", "no",
        "--maxmemory", "64mb", "--maxmemory-policy", "volatile-ttl",
    ]
    assert valkey["user"] == "65532:65532"
    assert valkey["read_only"] is True
    assert "volumes" not in valkey


def test_compose_logout_page_exists() -> None:
    http = compose_http("srdp.yml")
    router = http["routers"]["zitadel-logout-done"]
    assert router["service"] == "zitadel-login"
    assert router["priority"] == 10000
    assert http["middlewares"]["zitadel-logout-done"] == {"replacePath": {"path": "/ui/v2/login/logout/done"}}
```

`compose_http` komt uit `tests/deploy/test_login_rate_limit.py`.
`compose_file()` en `compose_services()` zijn hulpfuncties in het nieuwe bestand die `docker-compose.yml` inlezen zonder interpolatie.

- [ ] **Stap 2: breid twee bestaande tests uit**

Voeg aan `OTHER_REQUESTS` in `test_login_rate_limit.py` toe: `("GET", "/oidc/v1/end_session")` en `("GET", "/logout/done")`.

Voeg aan de parameters van `test_alloy_redact_pattern` toe:

```python
(
    'error while calling backend logout: Get "https://auth.x/oidc/v1/end_session?id_token_hint=SYNTH.a.b": EOF',
    'error while calling backend logout: Get "https://auth.x/oidc/v1/end_session?id_token_hint=<redacted>": EOF',
),
```

- [ ] **Stap 3: draai de tests en zie ze falen**

Commando: `uv run pytest tests/deploy/test_logout.py tests/deploy/test_login_rate_limit.py tests/deploy/test_compose_monitoring.py -q`
Verwacht: de zes nieuwe Compose-tests falen op een ontbrekende dienst, variabele of router.
De uitbreidingen uit stap 2 slagen al, want ze leggen bestaand gedrag vast.

- [ ] **Stap 4: neem de wijziging over uit de proefbranch, met vier verschillen**

Bron: `git show proef-sessieopslag-valkey:<pad>` voor de vier bestanden onder *Wijzigen*.

1. Gebruik het image uit de vaste afspraken en zet `user: "65532:65532"`.
2. Zet de sessieopslag in `environment` (`OAUTH2_PROXY_SESSION_STORE_TYPE`, `OAUTH2_PROXY_REDIS_CONNECTION_URL`) en niet in `command`. De subchart doet dat ook, zodat `test_oauth2_proxy_flags_match_compose` geen extra uitzondering nodig heeft.
3. Maak de healthcheck `["CMD-SHELL", "valkey-cli ping | grep -q PONG"]`, want `valkey-cli` eindigt ook bij een geweigerd wachtwoord met code 0.
4. Geef de router `zitadel-logout-done` ook de middleware `no-encoded-slash`, als eerste, zoals `test_routers_refuse_encoded_slash` vraagt.

- [ ] **Stap 5: draai de tests**

Commando: `uv run pytest tests/deploy/test_logout.py tests/deploy/test_login_rate_limit.py tests/deploy/test_compose_monitoring.py tests/deploy/test_compose_traefik.py tests/deploy/test_compose_demo_host.py tests/setup -q -n auto`
Verwacht: alles slaagt.

- [ ] **Stap 6: commit**

```bash
git add deploy/docker deploy/secrets.toml config/traefik/dynamic/srdp.yml tests/deploy
git commit -m "feat(deploy): uitloggen beëindigt de sessie, met Valkey in Compose"
```

---

### Taak 2: Helm-chart en clouds

**Bestanden:**
- Nieuw: `deploy/kubernetes/srdp-chart/templates/valkey.yaml`
- Wijzigen: `values.yaml`, `templates/zitadel-ingressroute.yaml` en `templates/networkpolicies.yaml` van de chart, en de vier cloudbestanden uit de tabel
- Testen: `tests/deploy/test_logout.py`, `tests/deploy/test_chart.py`, `tests/deploy/test_chart_network.py`

**Gebruikt:** Secret `srdp-valkey`/`password` uit taak 1.
**Levert:** Deployment en Service `valkey` (label `app: valkey`, poort 6379) en `valkey.image` en `valkey.resources` in de values.

- [ ] **Stap 1: schrijf de falende tests**

In `tests/deploy/test_logout.py`, met `render`, `find`, `pod_env`, `secret_ref` en `assert_hardened` uit `test_chart.py`.
Maak in dit bestand een eigen fixture `local`, gelijk aan die in `test_chart.py`, en sla de charttests over zonder `helm`, zoals `test_login_rate_limit.py` doet.

```python
def test_chart_sessions_live_in_valkey(local: list[Manifest]) -> None:
    env = pod_env(local, "Deployment", "srdp-oauth2-proxy")
    assert env["OAUTH2_PROXY_SESSION_STORE_TYPE"]["value"] == "redis"
    assert env["OAUTH2_PROXY_REDIS_CONNECTION_URL"]["value"] == "redis://valkey:6379"
    assert secret_ref(env, "OAUTH2_PROXY_REDIS_PASSWORD") == ("srdp-valkey", "password")


def test_chart_logout_url_follows_the_domain() -> None:
    """The domain is set once, so no cloud overlay needs the logout URL."""
    manifests = render("values.yaml", set_values=("global.domain=dev.example.test",))
    [proxy] = find(manifests, "Deployment", "srdp-oauth2-proxy")["spec"]["template"]["spec"]["containers"]
    assert f"--backend-logout-url={LOGOUT_URL.format(domain='dev.example.test')}" in proxy["args"]


def test_chart_valkey_matches_compose(local: list[Manifest]) -> None:
    spec = find(local, "Deployment", "valkey")["spec"]
    [container] = spec["template"]["spec"]["containers"]
    compose = compose_services()["valkey"]
    assert container["image"] == compose["image"]
    assert container["args"][:-1] == compose["command"][:-1]
    assert container["args"][-1] == "$(VALKEY_PASSWORD)"
    assert spec["strategy"] == {"type": "Recreate"}
    assert_hardened(spec["template"]["spec"])


def test_chart_cookie_store_needs_no_valkey() -> None:
    """Going back to the cookie store also removes Valkey."""
    manifests = render("values.yaml", set_values=("oauth2-proxy.sessionStorage.type=cookie",))
    assert "valkey" not in {m["metadata"]["name"] for m in manifests}


def test_chart_logout_page_exists(local: list[Manifest]) -> None:
    routes = find(local, "IngressRoute", "zitadel-ingressroute")["spec"]["routes"]
    [route] = [r for r in routes if "Path(`/logout/done`)" in r["match"]]
    assert route["services"] == [{"name": "srdp-zitadel-login", "port": 3000}]
    assert [m["name"] for m in route["middlewares"]] == ["no-encoded-slash", "zitadel-logout-done"]
    assert find(local, "Middleware", "zitadel-logout-done")["spec"] == {
        "replacePath": {"path": "/ui/v2/login/logout/done"}
    }
```

In bestaande tests:
- `test_chart_network.py`, `FULL`: voeg `("valkey", 6379): {"srdp-oauth2-proxy"}` toe.
- `test_chart.py`, `prod_auth_only_args`: voeg `"valkey"` toe aan de verwachte Deployments.
- `test_chart.py`, `OAUTH2_PROXY_FLAGS_PER_TARGET`: voeg `"backend-logout-url"` toe, omdat Compose en de chart elk hun eigen domein invullen.

- [ ] **Stap 2: draai de tests en zie ze falen**

Commando: `uv run pytest tests/deploy/test_logout.py tests/deploy/test_chart_network.py -q -n auto`
Verwacht: de nieuwe charttests falen, omdat Deployment `valkey` en de instellingen ontbreken.

- [ ] **Stap 3: schrijf `templates/valkey.yaml` en de values**

Volg de vorm van `templates/hub.yaml`.
Render alleen als `oauth2-proxy.enabled` waar is en `oauth2-proxy.sessionStorage.type` `redis` is.
Gebruik één replica met `strategy: Recreate`, want twee pods naast elkaar zouden de sessies verdelen.
Zet het commando in `args`, geef `VALKEY_PASSWORD` en `VALKEYCLI_AUTH` uit het Secret, en laat de readinessProbe `valkey-cli ping | grep -q PONG` draaien.
Vraag 10m CPU en 32Mi geheugen, met als limiet 100m en 128Mi.

Zet in `values.yaml` onder `oauth2-proxy`:

```yaml
  sessionStorage:
    type: redis
    redis:
      clientType: standalone
      existingSecret: srdp-valkey
      passwordKey: password
      standalone:
        connectionUrl: redis://valkey:6379
  extraArgs:
    # The subchart renders this value as a template. {id_token} is a placeholder of oauth2-proxy itself.
    backend-logout-url: "https://auth.{{ .Values.global.domain }}/oidc/v1/end_session?id_token_hint={id_token}"
```

- [ ] **Stap 4: voeg de route en de NetworkPolicy toe**

De route in `zitadel-ingressroute.yaml` krijgt `Host(...) && Path(...)` en prioriteit 130, boven de bestaande 120.
Zet de Middleware `zitadel-logout-done` in hetzelfde bestand.
De policy gebruikt `srdp.allowIngress` met naam `valkey`, pod `app: valkey`, poort 6379 en `srdp.peerNames (list "oauth2-proxy")`, onder dezelfde voorwaarde als `valkey.yaml`.

- [ ] **Stap 5: lever het Secret op de clouds**

Voeg in de drie `externalsecrets.yaml` een ExternalSecret `srdp-valkey` toe, met dezelfde vorm als `srdp-marquez` in dat bestand.
Voeg in `keyvault-secrets.json` toe: `"srdp-valkey": {"password": "alnum:32"}`.
`just padc-secrets` en `just local-secrets` lezen `deploy/secrets.toml` en hebben geen wijziging nodig.

- [ ] **Stap 6: draai alle tests van deploy en setup**

Commando: `uv run pytest tests/deploy tests/setup -q -n auto`
Verwacht: alles slaagt.
Werk een test die een vaste lijst van Secrets of Deployments bevat bij met `srdp-valkey` of `valkey`, en verzwak geen enkele controle.

- [ ] **Stap 7: commit**

```bash
git add deploy tests/deploy
git commit -m "feat(chart): sessies in Valkey en uitloggen bij Zitadel"
```

---

### Taak 3: knop op de startpagina

**Bestanden:**
- Wijzigen: `src/srdp/hub/page.html.j2`
- Testen: `tests/hub/test_page.py`

- [ ] **Stap 1: schrijf de falende test en pas één test aan**

```python
def test_header_has_a_logout_link():
    """Every start page has it, also one with a single component."""
    for active in (ALL, {Component.ZITADEL}):
        [link] = [attrs for tag, attrs in page_for(active).tags if tag == "a" and attrs.get("class") == "logout"]
        assert link["href"] == "/oauth2/sign_out"
        assert ">Uitloggen</a>" in render_page("Dataplatform", "example.test", active)
```

`test_every_link_is_a_card` telt elke link.
Laat die test de link met klasse `logout` overslaan en de 11 kaarten blijven eisen.

- [ ] **Stap 2: draai de test en zie hem falen**

Commando: `uv run pytest tests/hub -q`
Verwacht: `test_header_has_a_logout_link` faalt op een lege lijst.

- [ ] **Stap 3: voeg de link toe aan `<header>`, rechtsboven**

Gebruik de bestaande kleurvariabelen en dezelfde `:focus-visible`-rand als `.card`.
Op een smal scherm staat de knop boven de titel, zonder overlap.

- [ ] **Stap 4: draai de test en bekijk de pagina**

Commando: `uv run pytest tests/hub -q`
Verwacht: alles slaagt.
Maak met Playwright een schermafbeelding op 1280 en op 390 pixels breed en bekijk ze zelf.

- [ ] **Stap 5: commit**

```bash
git add src/srdp/hub tests/hub
git commit -m "feat(hub): knop Uitloggen op de startpagina"
```

---

### Taak 4: controle in een echte browser

**Bestanden:**
- Nieuw: `e2e/logout_check.py`
- Wijzigen: `Justfile`
- Testen: `tests/deploy/test_justfile_logout_check.py` (nieuw)

**Levert:** recept `logout-check env="demo-host"`, met dezelfde omgevingen en CA-regels als `entra-check`.
Exitcode 0 betekent dat elke controle slaagt, en 1 dat er een faalt.

De controle leest alleen via de browser en HTTP, en logt in als `demo-viewer`.
Zo werkt hij op Compose, kind en een cloud gelijk.
Neem de stappen over uit `proef/uitlogproef.py` en `proef/accountkeuze.py` op de proefbranch, zonder `docker exec`.
Gebruik `trusted_ca_home`, `masked_login` en `load_viewer` uit `e2e/`.

- [ ] **Stap 1: schrijf de falende tests voor het recept**

Volg `tests/deploy/test_justfile_entra_check.py`, met dezelfde vier gevallen: de standaard is `demo-host`, pad C zet geen CA, pad C wist `SSL_CERT_FILE`, en een onbekende omgeving faalt vóór `uv`.

- [ ] **Stap 2: draai ze en zie ze falen**

Commando: `uv run pytest tests/deploy/test_justfile_logout_check.py -q`
Verwacht: alle tests falen, omdat het recept niet bestaat.

- [ ] **Stap 3: schrijf het recept en `e2e/logout_check.py`**

Het script drukt per controle één regel af, `OK` of `FAIL`, met deze zes namen:

| Controle | Geslaagd als |
|---|---|
| `copy works before logout` | De gekopieerde cookie geeft 200 op de startpagina. |
| `silent return without logout` | Alleen de cookie van oauth2-proxy wissen brengt de browser zonder wachtwoord terug. |
| `copy refused after logout` | Na een klik op de knop *Uitloggen* geeft dezelfde cookie geen 200. |
| `password after logout` | De browser eindigt op een pagina van Zitadel, en een klik op het account toont het wachtwoordveld. |
| `second click after a lost session` | Zonder cookie van oauth2-proxy komt *Uitloggen* weer op de startpagina uit, en een tweede klik logt uit. |
| `wave stays below the login limit` | 60 stille terugkeren binnen twee minuten komen alle 60 op de startpagina, zonder HTTP 429. De limiet laat in die tijd 50 pogingen toe, dus een telling zou opvallen. Duurt de golf langer, dan is de uitslag `FAIL`. |

- [ ] **Stap 4: draai de tests**

Commando: `uv run pytest tests/deploy/test_justfile_logout_check.py -q`
Verwacht: alles slaagt.

- [ ] **Stap 5: bewijs het op de demo-host**

```bash
just demo-host-up 200
just demo-host-run logout-check
```

Verwacht: zes keer `OK`.
Maak daarna een tijdelijke lokale commit zonder `--backend-logout-url`, rol die uit met `just demo-host-up 9` en bevestig dat `password after logout` dan faalt.
Verwijder die commit en rol de goede versie opnieuw uit.

- [ ] **Stap 6: meet het geheugen**

Lees na de golf van 60 sessies `valkey-cli INFO memory` en `valkey-cli DBSIZE` in de container, zonder wachtwoord in de uitvoer.
Reken uit hoeveel sessies in 64 MB passen en zet dat getal in het ontwerp.
Passen er minder dan 2.000 in, verhoog dan `maxmemory` en de geheugenlimiet in Compose en de chart samen.

- [ ] **Stap 7: geef de demo-host vrij en commit**

```bash
just demo-host-down
just demo-host-release
git add e2e/logout_check.py Justfile tests/deploy/test_justfile_logout_check.py docs/specs
git commit -m "test(e2e): controle dat uitloggen de sessie beëindigt"
```

---

### Taak 5: documentatie

**Bestanden:**
- Wijzigen: `docs/security.md`, `docs/reference/zitadel-entra.md`, `docs/reference/aof-verdediging.md`, `docs/architecture/access.md`, `docs/04-architecture.md`, `docs/06-deployment.md`, `docs/07-troubleshooting.md`, `docs/demo/testset-cloudrun.md`, `docs/reference/hersteltest.md`, `.github/instructions/deploy.instructions.md`, `CHANGELOG.md`, `DEMO-CHANGES.md`

- [ ] **Stap 1: corrigeer elke plek die het oude gedrag beschrijft**

| Plek | Nieuwe inhoud |
|---|---|
| `security.md`, `/oauth2/sign_out` | Uitloggen verwijdert de sessie en beëindigt die van Zitadel. Een token van `/token` blijft geldig tot het verloopt. |
| `zitadel-entra.md`, *Hoe lang toegang blijft* en voorwaarde 5 | De cookie is een verwijzing. Alle sessies beëindigen gaat met een herstart van Valkey. De oude meting blijft staan, met de datum en de melding dat ze over de cookieopslag gaat. Bij Entra blijft de sessie van Microsoft bestaan. |
| `aof-verdediging.md`, rij over het cookiesecret | Herstart Valkey, met de uitslag van de proef. |
| `access.md`, aandachtspunt over de eigen sessie | De sessie staat in Valkey en stopt bij uitloggen. Een gedeactiveerde gebruiker houdt toegang tot het einde van de 12 uur. |
| `04-architecture.md`, `hersteltest.md` en `deploy.instructions.md` | De container `srdp-valkey` en het Secret `srdp-valkey`, dat bij een herstel opnieuw gemaakt mag worden. |

- [ ] **Stap 2: beschrijf de upgrade en de storingen**

Voeg in `06-deployment.md` de sectie *Upgrade to the session store* toe, in Simplified Technical English, met deze volgorde:
1. Create the Secret `srdp-valkey` before the new chart. On path C, run `just padc-secrets <env>`.
2. Upgrade the installation.
3. Tell the users that each of them passes the login page once.

Voeg in `07-troubleshooting.md` toe dat oauth2-proxy niet start zonder Valkey, met de melding `unable to set a redis initialization key`.

- [ ] **Stap 3: voeg `just logout-check <env>` toe aan `testset-cloudrun.md`**

Zet erbij dat de controle met een Entra-account handmatig blijft.

- [ ] **Stap 4: controleer en commit**

Commando: `uv run pre-commit run --all-files`
Verwacht: elke hook slaagt, ook `docs-patterns`.

```bash
git add docs .github/instructions/deploy.instructions.md CHANGELOG.md DEMO-CHANGES.md
git commit -m "docs: uitloggen beëindigt de sessie"
```

---

### Taak 6: kind, PR en dev

- [ ] **Stap 1: bewijs de chart in kind**

Controleer eerst met `kind get clusters` dat geen andere sessie het cluster gebruikt.
Draai `just local-deploy` en `just local-oidc`, maak `demo-viewer` aan en draai de controle tegen het domein van kind.
Verwacht: zes keer `OK`.
Laat daarna zien dat de pod `hub` geen verbinding krijgt met `valkey:6379`, en dat oauth2-proxy die wel heeft.

- [ ] **Stap 2: bewijs het masker in Loki**

Zet in kind `monitoring.enabled=true` en schaal Traefik naar nul.
Roep `/oauth2/sign_out` met een geldige cookie aan via `kubectl port-forward` naar oauth2-proxy.
Verwacht: Loki toont `error while calling backend logout` met `id_token_hint=<redacted>`.
Zet in de PR welke regel er stond, zonder token.
De containerlog zelf bevat het token wel, dus ruim het kind-cluster daarna op als deze sessie het maakte.

- [ ] **Stap 3: draai de hele testset en open de PR**

Commando: `uv run pytest -q -n auto` en `lighthouse imports check`
Verwacht: alles slaagt.
Gebruik `/lighthouse-write-pr`, noem het Secret `srdp-valkey` met sleutel `password`, en noem wat niet getest is.
Merge met squash als alle checks groen zijn.

- [ ] **Stap 4: neem dev mee in de volgende release**

Draai eerst `just padc-secrets dev`, en pin daarna pas de nieuwe chart.
Draai `just logout-check dev`, en herhaal hem met de hand met het Entra-testaccount.
Zet de uitslag in het ontwerp en meld of Microsoft na het uitloggen om een wachtwoord vraagt.
