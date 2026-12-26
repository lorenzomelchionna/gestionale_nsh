# New Style Hair — CLAUDE.md

Gestionale per salone di parrucchiere, in produzione (versione corrente: `backend/app/version.py`).

## Stack

- **Backend**: FastAPI + SQLAlchemy 2.0 async + PostgreSQL 16 + Redis + Celery
- **Frontend**: React 18 + TypeScript + Vite + Tailwind CSS + Zustand + TanStack Query
- **Infra**: Docker Compose (db, redis, backend, celery_worker, celery_beat, frontend)

## Come avviare il progetto

### Docker Compose (tutto insieme)
```bash
docker compose up --build -d
```
Servizi esposti:
- Frontend: http://localhost:5173
- Backend API: http://localhost:8000
- Docs Swagger: http://localhost:8000/docs (solo con `APP_ENV=development`; in produzione 404)
- PostgreSQL: localhost:5433
- Redis: localhost:6379

### Avvio locale (senza Docker)
```bash
# Prerequisiti: db e redis via Docker
docker compose up -d db redis

# Backend
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# Frontend
cd frontend
npm install
npm run dev
```

## Setup iniziale (prima volta)
```bash
cp .env.example .env
# Compilare .env con le variabili richieste
cd backend && python seed.py   # Crea tabelle e dati demo
```

### Credenziali demo

`seed.py` e `bootstrap.py` (con `SEED_DEMO=true`) creano account demo con
password debolissime. Valgono **solo per lo sviluppo locale** — le trovi nel
codice dei due script.

⚠️ Non usarli su un ambiente raggiungibile da internet: questo repository è
pubblico, quindi qualunque password scritta qui è una password nota. In
produzione tieni `SEED_DEMO=false`, imposta l'admin con `ADMIN_EMAIL` /
`ADMIN_PASSWORD`, e ruota la password con:

```bash
cd backend && PYTHONPATH=. DATABASE_URL=... python scripts/set_admin_password.py
```

Per disattivare eventuali login demo già creati:

```bash
cd backend && DATABASE_URL=... python scripts/disable_demo_logins.py
```

## TODO e note di lavoro

Il TODO (incidenti, decisioni, cosa resta da fare, ogni rilascio) **non sta
nel repository** dal 2026-11-29: il repository è pubblico e il TODO è una
mappa del sistema, con id di account e dettagli operativi. Vive nel vault
Obsidian di Lorenzo, `Progetti/New Style Hair/TODO gestionale.md`; nella
radice c'è `TODO_notifiche.md`, un collegamento a quel file, ignorato da git.
Si legge e si aggiorna da lì, senza commit. La cronologia git conserva le
versioni pubblicate fino a quel giorno.

## Struttura

```
new_style_hair/
├── backend/
│   ├── app/
│   │   ├── api/          # Router admin (/api/admin/*) e pubblici (/api/public/*)
│   │   ├── models/       # Modelli SQLAlchemy
│   │   ├── schemas/      # Schemi Pydantic
│   │   ├── services/     # Business logic (disponibilità, sessioni, invii, lista d'attesa, …)
│   │   ├── tasks/        # Celery (reminders ogni 15 min)
│   │   ├── utils/        # Auth JWT, email
│   │   ├── config.py
│   │   ├── database.py
│   │   └── main.py
│   ├── alembic/          # Migrations (initial schema in versions/)
│   ├── seed.py           # Drop + ricrea tabelle con dati demo (solo dev)
│   ├── bootstrap.py      # Bootstrap idempotente per produzione
│   ├── worker-start.sh   # Entrypoint Celery worker (Railway)
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── pages/admin/  # Pagine del gestionale
│   │   ├── pages/booking/# Pagine del portale pubblico
│   │   ├── services/     # Client Axios (api.ts + publicApi.ts)
│   │   ├── store/        # Zustand (authStore, uiStore)
│   │   └── types/
│   └── package.json
├── docker-compose.yml
├── .env.example
├── README.md
└── ROADMAP.md
```

## Test automatici

La suite gira su un **PostgreSQL reale** (non SQLite): l'app usa enum, colonne
JSON e `extract`, quindi un dialect diverso nasconderebbe bug che la produzione
avrebbe comunque.

```bash
docker compose up -d db                                    # serve il DB
docker compose exec db psql -U nsh -d postgres -c "CREATE DATABASE nsh_test;"

cd backend
pip install -r requirements-dev.txt
pytest -q
```

Il DB di test viene troncato prima di ogni test, quindi non tocca i dati di
sviluppo. Per puntare altrove: `TEST_DATABASE_URL=postgresql+asyncpg://...`.

### Cosa copre

| File | Cosa garantisce |
|------|-----------------|
| `tests/test_auth_boundaries.py` | Confini fra admin, collaboratore e cliente. Regressioni della escalation cliente→admin: un fallimento qui è un problema di sicurezza, non un test instabile. |
| `tests/test_permissions_matrix.py` | `EXPECTED_GUARDS` fissa il livello di permesso di **ogni** rotta. Aggiungere o cambiare un endpoint fa fallire i test finché la mappa non viene aggiornata di proposito — così nessuna rotta finisce in produzione senza una decisione sui permessi. |
| `tests/test_appointments.py` | Macchina a stati degli appuntamenti e disponibilità: annullato/rifiutato devono liberare lo slot. |
| `tests/test_app.py`, `tests/test_push.py` | Sessioni dell'app (chiusura da lontano, rinnovo, confine col sito) e notifiche ai telefoni. |
| `tests/test_contratto_app.py` | Che il server non tolga niente alle app già installate. |
| `tests/test_sessioni_sito.py` | Che cambiare o reimpostare la password butti fuori anche i browser, non solo i telefoni. |
| `tests/test_invii_massa.py` | Che un messaggio a molte clienti arrivi una volta sola a ognuna, anche se il worker si ferma a metà o si preme «Invia» due volte. |
| `tests/test_agenda.py` | Che il salone venga avvisato prima di mettere una cliente sopra un'altra (e possa insistere), che gli slot durino sempre mezz'ora, che le richieste vecchie non blocchino la cliente. |
| `tests/test_logging.py` | Che nei log non finiscano password, token e codici, e che la riga del registro accessi dica **chi** ha fatto la richiesta. Senza quel campo il registro è un elenco di URL. |

## Dipendenze e vulnerabilità

Due meccanismi che si tengono per mano: `.github/workflows/audit.yml` trova,
`.github/dependabot.yml` porta la correzione già scritta.

L'audit gira **a calendario** (lunedì mattina) oltre che sulle PR verso `main`,
ed è la parte che conta: una vulnerabilità viene pubblicata quando viene
pubblicata, non quando qualcuno tocca il codice. Un controllo legato solo ai
push direbbe soltanto che le dipendenze erano pulite l'ultima volta che si è
scritto qualcosa — che su un gestionale fermo per mesi non vuol dire niente.
È andata proprio così col DoS di `python-multipart`: venti mesi in produzione,
trovato da altri.

Due ritmi diversi, di proposito. L'audit è **settimanale**: le falle non
aspettano. Dependabot apre le PR di routine **una volta al mese** (dal
2026-11-12): si provano tutte insieme in una sessione, come un aggiornamento
qualsiasi (suite, migration, giro nel browser), prima di unirle. Più si
aspetta, più il salto è grande — FastAPI è arrivato a 21 versioni di
distanza.

**Non è un check obbligatorio di `main`, di proposito.** Una falla pubblicata
stanotte in una dipendenza transitiva non deve poter bloccare il rilascio di
una correzione che non c'entra: sarebbe un cancello che il giorno che serve si
scavalca, e scavalcato una volta non torna più su. Ma fallisce davvero, con la
X rossa: rosso vuol dire «c'è lavoro in coda», e il lavoro arriva da solo come
PR di Dependabot.

`npm audit` gira due volte, perché sono due rischi diversi: `--omit=dev` è il
codice che finisce nel browser delle clienti e fa fallire il job; la catena di
build gira solo in CI e viene segnalata senza bloccare.

Le esclusioni stanno in `backend/.pip-audit-ignore`, **una per riga e ognuna
con scritto il perché**. La regola: si esclude solo ciò per cui non esiste una
versione corretta. Se la correzione esiste, la risposta è la PR di Dependabot,
non una riga in quel file.

### CI e flusso di rilascio

`.github/workflows/ci.yml` esegue quattro job: test backend, typecheck + build
frontend, `alembic upgrade head` da database vuoto — perché il deploy lancia le
migration all'avvio, quindi una migration che non applica manderebbe giù il
servizio al rilascio — e **Versione** (vedi «Versioni» sotto).

Trigger: push su `develop` (feedback immediato) e pull request verso `develop` o
`main`.

**`main` è protetto**, `develop` è libero:

| Branch | Protezione |
|--------|-----------|
| `develop` | push diretto libero; **non si può cancellare** (ruleset «develop non si cancella») |
| `main` | 4 check obbligatori (backend, frontend, migration, **Versione**), validi anche per gli admin. Push diretto impossibile, force push e cancellazione bloccati. Nessuna review richiesta (si può mergiare da soli). |

Dal 2026-11-12 il repository **cancella da solo il branch di una PR appena
unita** («Automatically delete head branches»): prima ne erano rimasti una
cinquantina. Le PR di rilascio però partono da `develop`, che senza
protezione verrebbe cancellato a ogni rilascio — per questo il ruleset qui
sopra, che vieta solo la cancellazione e lascia libero il push. Se un giorno
si toglie, va spenta anche la cancellazione automatica.

Il gate sta su `main` perché è il branch che Railway deploya: se `develop` si
rompe non va offline nulla.

Lavoro quotidiano:

```bash
git checkout develop && git pull
# ... modifiche ...
git push origin develop      # la CI gira e segnala
```

Rilascio, quando `develop` è verde:

```bash
python3 scripts/release.py prepare --dry-run   # mostra versione nuova e note, non tocca niente
python3 scripts/release.py prepare             # commit chore(release) su develop + PR verso main
gh pr merge <numero> --merge --auto            # si unisce da sola a CI verde: deploy, tag e Release
git checkout develop && git merge --ff-only origin/main && git push   # dopo il merge
```

L'ultima riga non è opzionale: il merge della PR crea un commit di merge che
esiste **solo** su `main`, quindi senza allineamento `develop` risulta "N commit
behind" anche a contenuto identico, e la distanza cresce a ogni rilascio.

`--auto` c'è dal 2026-10-06, quando sul repository è stata accesa «Allow
auto-merge»: la PR resta in attesa dei 4 check obbligatori e si unisce da
sola, invece di dover tornare a lanciare il merge. Il metodo resta `--merge`,
**mai squash**: l'allineamento qui sopra avanza `develop` su `main`, e con uno
squash i due rami divergerebbero.

### Versioni

`MAGGIORE.MINORE.CORREZIONE` (SemVer), partita da **1.0.0** il 2026-09-29.
Si vede a piè di pagina: nel gestionale (menu laterale e menu su telefono),
nel portale clienti (accanto alla P.IVA) e nella pagina di accesso; il
backend la dice su `/health`, che è il modo più corto per sapere cosa gira
dopo un deploy.

Sta in **due file** perché su Railway frontend e backend si costruiscono
ognuno dalla sua cartella e non vedono la radice: `frontend/package.json`
(con `package-lock.json`; Vite la inietta nel build come `__APP_VERSION__`)
e `backend/app/version.py`. **Non si cambiano a mano**: li scrive
`scripts/release.py prepare`, insieme alla voce del `CHANGELOG.md`.

Il salto lo decidono i commit dall'ultimo tag — per questo il prefisso dei
messaggi (`feat:`, `fix:`, …) non è estetica:

| Nei commit dall'ultimo rilascio | Salto |
|---|---|
| un `!` dopo il tipo (`feat!:`) o `BREAKING CHANGE` nel corpo | maggiore (2.0.0) |
| almeno un `feat` | minore (1.1.0) |
| solo `fix`, `docs`, `chore`, `test`, … | correzione (1.0.1) |

`--bump major|minor|patch` lo forza. Nel CHANGELOG finiscono novità,
correzioni e cambiamenti incompatibili; documentazione e manutenzione
contano per il numero ma non per le note.

**Pagina «Novità»** (si apre toccando la versione): le voci si scrivono a
mano in `frontend/src/config/novita.json`, in italiano per chi lavora in
salone, sotto una voce `"versione": "prossima", "data": null` in cima
all'elenco. Al rilascio lo script ci mette numero e data. Senza voci nuove la
pagina resta com'è, e va bene: un rilascio di sola manutenzione non ha niente
da dire a chi lo usa.

Il job **Versione** controlla che i file dicano la stessa versione e che il
CHANGELOG ne abbia la voce; sulla PR verso `main` anche che la versione
**salga** rispetto a `main`: un rilascio preparato senza lo script non
passa. Al merge su `main`, `.github/workflows/release.yml` crea il tag
`vX.Y.Z` e la Release su GitHub con le note del CHANGELOG (se il tag c'è
già non fa niente).

La suite finisce anche su `main` (i file tracciati arrivano col merge), ma non
pesa sul deploy: `.dockerignore` la esclude dall'immagine e le dipendenze di
test stanno in `requirements-dev.txt`, fuori da `requirements.txt`.

## Database

- **Migrations**: Alembic configurato con migration iniziale in `backend/alembic/versions/`. In produzione si usa `alembic upgrade head` (eseguito automaticamente dal comando d'avvio del servizio `backend`, definito in `.railway/railway.ts`).
- **Reset DB locale**: `cd backend && python seed.py` (drop + ricrea con dati demo). Si rifiuta fuori da `APP_ENV=development`, su un host non locale e su un database chiamato `railway` (il tunnel porta la produzione su localhost); se ci sono già clienti vuole il nome del database: `python seed.py --cancella <nome>`.
- **Bootstrap produzione**: `python bootstrap.py` crea admin + BookingConfig (idempotente). Se `SEED_DEMO=true` popola anche dati demo, ma solo in sviluppo: altrove il flag è ignorato.

## Railway

Le impostazioni dei servizi (comando d'avvio del backend con le migration,
healthcheck, riavvio su errore) stanno in `.railway/railway.ts`
(Infrastructure as Code). I `railway.toml` sono stati tolti il 2026-10-08:
Config as Code è deprecato e Railway smette di leggerlo il 2027-01-01.

Due cose non ovvie, scritte anche in testa al file:

- **Railway non legge `.railway/` durante il deploy.** Un merge che cambia
  il file non cambia la produzione: serve `railway config plan` (sola
  lettura) e poi `railway config apply`, a mano.
- **I cambi di regione il plan non li vede** («No changes» col file
  diverso): la regione si cambia con `railway scale --service X eu-west=1
  sfo=0` (`sfo` va spento per nome, `us-west=0` non basta) e il file la
  registra soltanto. Tutto ad Amsterdam (`europe-west4-drams3a`) dal
  2026-11-10 (vedi il TODO, nel vault).
- **Un servizio che non compare nel file viene cancellato dall'apply**,
  Postgres e Redis compresi. Mai `railway config migrate --apply`: il file
  che genera contiene solo i servizi che avevano un toml.

```bash
cd .railway && npm ci && cd ..   # SDK, una volta
railway config plan
```

## Log

Tutto su stdout, che è quello che Railway raccoglie. In sviluppo escono
leggibili a occhio, altrove in JSON — una riga, un oggetto — perché si possano
filtrare per campo invece che a regex: `@level:warn`, `@attore:admin:3`,
`@percorso:/api/admin/clients`.

Due chiavi sono in inglese fra tutte le altre in italiano, e devono restarci:
`level` e `message` sono le **uniche due che Railway interpreta**, tutte le
altre le indicizza soltanto. Con `livello` al posto di `level` ogni riga
risultava `info` (è il default per stdout) e `@level:warn` non trovava niente,
cioè i login falliti erano `WARNING` nel codice e indistinguibili dal traffico
normale nel posto in cui i log si guardano davvero.

| Logger | Cosa scrive |
|--------|-------------|
| `nsh.accessi` | Una riga per richiesta servita: metodo, percorso, stato, durata, IP, **attore**. `/health` escluso. |
| `nsh.sicurezza` | Login riusciti e falliti, token rifiutati, permessi negati, 429, reset password. Nomi di evento costanti (`app/audit.py`), così si cercano. |
| `nsh.notifiche`, `nsh.email`, `nsh.whatsapp`, `nsh.attivita` | Notifiche non partite, con lo stack. |

`attore` è il campo che conta: `admin:3`, `client:41`, `anonimo`. Senza quello
il registro dice che *qualcuno* ha aperto una scheda, non chi — cioè non
risponde alla domanda che si fa dopo un furto di credenziali, che è la sola
ragione per cui il registro esiste. Ogni riga porta anche un `richiesta` che
torna al chiamante nell'header `X-Request-ID`.

Cosa non ci finisce mai: password, token, codici di verifica. Non per
disciplina di chi scrive la chiamata ma per filtro (`FiltroSegreti` in
`app/logging_config.py`), che oscura i campi il cui **nome** sa di segreto e
toglie dal testo i JWT e gli header `Bearer`. Gli indirizzi email sono
mascherati (`m***i@gmail.com`) e i telefoni pure: un log di sicurezza è a sua
volta un archivio di dati personali, e su un login fallito l'indirizzo digitato
può essere di qualcuno che non c'entra niente.

Conseguenza pratica per chi aggiunge log: **non chiamare un campo
`status_code`** o simili — `code` è in elenco e verrebbe oscurato. In questo
codice quel campo si chiama `stato`.

## API

- Admin: `/api/admin/*` — autenticato con JWT
- Pubblico: `/api/public/*` — portale prenotazioni clienti
- Due flussi auth separati: admin (`/login`) e cliente (`/booking/login`)
- JWT: access token 30 min, refresh token 7 giorni

- **Cambiare password chiude tutte le sessioni**, sito compreso: i token del
  sito portano `v`, che deve essere uguale a `versione_sessioni` dell'account.
  La aumenta `sessioni_app.chiudi_tutte`: chi scrive un nuovo modo di cambiare
  password o spegnere un accesso deve chiamarla.
- **Email sempre minuscole**: `Email` (`utils/posta.py`) negli schemi e
  `@validates` sui modelli. Con SQL diretto il minuscolo va messo a mano.
- **Le rotte che controllano una password all'accesso** usano
  `@limite_accesso` (`rate_limit.py`): un conto solo per tutte, per IP e per
  account.

### App per telefono

Il codice dell'app sta in un altro repository (privato). Qui c'è quello che
le serve: `/api/app/*` per accesso, sessioni e notifiche; per il lavoro usa
le stesse rotte del sito.

- **Sessioni in tabella** (`sessioni_app`, `services/sessioni_app.py`): il
  token dell'app porta `sid` e viene controllato a ogni richiesta, quindi
  chiudere una sessione vale subito. I token del sito non hanno `sid`: si
  chiudono tutti insieme (vedi sopra). 90 giorni da app installata, 30 da browser, e ripartono
  a ogni uso. Cambiare password chiude gli altri telefoni.
- **Notifiche** (`services/push.py`): Expo per Android, web push per iPhone.
  Spente finché mancano le chiavi. Mai nomi di clienti o testi nei messaggi.
- **Le rotte usate dall'app non si restringono**: i telefoni con la versione
  vecchia si romperebbero. `contratto/app.json` ne tiene la forma e
  `tests/test_contratto_app.py` fallisce se cambia. Dopo una modifica:
  `cd backend && python scripts/contratto_app.py`, e il file va nello stesso
  commit. Se lo script si rifiuta, la modifica è incompatibile.
- Versione minima e manutenzione sono variabili del backend
  (`APP_VERSIONE_MINIMA`, `APP_MANUTENZIONE`). È l'app che le rispetta: il
  server non rifiuta le richieste.

## Variabili d'ambiente principali

```env
DATABASE_URL=postgresql+asyncpg://nsh:nshpass@localhost:5433/new_style_hair
REDIS_URL=redis://localhost:6379/0
SECRET_KEY=<min 32 caratteri in produzione>
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=...
SMTP_PASSWORD=...
FRONTEND_URL=http://localhost:5173
```

## Orari nel frontend

Sempre quelli del salone, anche da un dispositivo con un altro fuso:
`parseISO` e `adesso()` si prendono da `@/utils/ora`, **non** da date-fns, e
una data si copia con `toDate`, non con `new Date(x)`, che la riporta al fuso
del dispositivo.

## Vite proxy

In sviluppo, il frontend usa il proxy Vite: `/api/*` → `http://localhost:8000`.
Non serve configurare `VITE_API_URL` localmente.
