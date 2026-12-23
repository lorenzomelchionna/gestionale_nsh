# New Style Hair — Gestionale

Sistema di gestione per salone di parrucchiere. Include calendario appuntamenti, portale prenotazioni online, gestione collaboratori, clienti, servizi, prodotti e cassa.

## Stack

- **Backend**: FastAPI + SQLAlchemy 2.0 (async) + PostgreSQL 16
- **Frontend**: React 18 + TypeScript + Vite + Tailwind CSS
- **Task queue**: Celery + Redis
- **Infrastruttura**: Docker Compose

## Prerequisiti

- Docker Desktop
- Python 3.12+ con virtualenv
- Node.js 20+

## Avvio in locale

> **Prerequisito**: Docker Desktop deve essere aperto e in esecuzione.

### Prima installazione (solo la prima volta)

**1. Copia le variabili d'ambiente**
```bash
cp .env.example .env
```

**2. Installa le dipendenze Python**
```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**3. Installa le dipendenze Node**
```bash
cd frontend
npm install
```

---

### Avvio (ogni volta)

Apri **3 terminali separati** e lancia in ordine:

**Terminale 1 — Database e Redis**
```bash
docker-compose up -d db redis
```

**Terminale 2 — Backend**
```bash
cd backend
source .venv/bin/activate
uvicorn app.main:app --reload --port 8000
```

**Terminale 3 — Frontend**
```bash
cd frontend
npm run dev
```

L'app è disponibile su **http://localhost:5173**
L'API è disponibile su **http://localhost:8000/docs**

> **Prima volta in assoluto**: dopo aver avviato il DB, esegui `python seed.py` (dal terminale 2 con venv attivo) per popolare il database con i dati demo. Lo script cancella tutte le tabelle: parte solo con `APP_ENV=development` su un database locale, e se dentro ci sono già clienti chiede di scriverne il nome (o `python seed.py --cancella <nome>`).

---

### Stop (ogni volta)

**Terminale 2 e 3**: premi `Ctrl+C` per fermare backend e frontend.

**Terminale 1 — Ferma i container Docker**
```bash
docker-compose stop db redis
```

> Usa `docker-compose down` invece di `stop` solo se vuoi eliminare i container (i dati nel DB verranno persi).

## Credenziali demo

| Ruolo | Email | Password |
|-------|-------|----------|
| Admin | admin@newstylair.it | admin123 |
| Collaboratrice (Sofia) | sofia@newstylair.it | sofia123 |
| Cliente portale (Giulia) | giulia.marino@email.it | giulia123 |

## Struttura

```
new_style_hair/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── admin/      # Endpoints gestionale (auth, appuntamenti, clienti…)
│   │   │   └── public/     # Endpoints portale clienti (booking)
│   │   ├── models/         # Modelli SQLAlchemy
│   │   ├── schemas/        # Schemi Pydantic
│   │   ├── services/       # Logica disponibilità slot
│   │   ├── tasks/          # Celery (reminder, notifiche)
│   │   └── utils/          # Auth JWT, email
│   ├── alembic/            # Migrazioni DB
│   ├── seed.py             # Dati demo
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── pages/
│   │   │   ├── admin/      # Dashboard, Calendario, Clienti, Cassa…
│   │   │   └── booking/    # Portale prenotazioni pubblico
│   │   ├── components/
│   │   ├── services/       # Client API (axios)
│   │   └── store/          # Stato globale (Zustand)
│   └── package.json
├── docker-compose.yml
└── .env
```

## API

- Documentazione interattiva: http://localhost:8000/docs (solo in sviluppo, `APP_ENV=development`)
- Health check: http://localhost:8000/health

## Variabili d'ambiente principali

| Variabile | Descrizione |
|-----------|-------------|
| `DATABASE_URL` | URL connessione PostgreSQL (`postgresql+asyncpg://...`) |
| `REDIS_URL` | URL connessione Redis |
| `SECRET_KEY` | Chiave JWT (cambiare in produzione, ≥ 32 char) |
| `FRONTEND_URL` | URL pubblico del frontend (per CORS) |
| `VITE_API_URL` | URL pubblico del backend (build-time, frontend) |
| `ADMIN_EMAIL` | Email admin iniziale (default `admin@newstylehair.it`) |
| `ADMIN_PASSWORD` | Password admin iniziale (default `admin123`) |
| `SEED_DEMO` | Se `true` popola dati demo al primo boot (idempotente). Solo in sviluppo: con un altro `APP_ENV` viene ignorato |
| `SENTRY_DSN` | DSN Sentry per error monitoring (opzionale) |
| `SMTP_*` | Configurazione email per notifiche |
| `APP_ENV` | `development` / `production` |

## Deploy su Railway

Il repo è pronto per deploy su Railway (testato in regione EU Frankfurt).

### Architettura

| Service Railway | Root Directory | Note |
|---|---|---|
| `backend` | `backend` | FastAPI + Alembic + bootstrap |
| `frontend` | `frontend` | Vite build + nginx |
| `worker` | `backend` | Celery worker + beat (`sh worker-start.sh`) |

Le impostazioni dei servizi (comandi d'avvio, healthcheck, riavvio) stanno in
`.railway/railway.ts` (Infrastructure as Code) e si applicano a mano con
`railway config plan` / `railway config apply`: Railway non legge quel file
durante il deploy. I `railway.toml` non ci sono più — Config as Code è
deprecato e smette di funzionare il 2026-12-01.
| PostgreSQL plugin | — | DB |
| Redis plugin | — | Broker Celery + cache |

### Setup iniziale

1. **Crea progetto Railway** → "Deploy from GitHub repo" → seleziona questo repo
2. **Aggiungi plugin**: PostgreSQL e Redis dallo stesso progetto
3. **Crea service `backend`** dal repo (Root Directory = `backend`, usa `backend/Dockerfile`)
4. **Crea service `frontend`** dal repo (Root Directory = `frontend`)
   e **`worker`** dal repo (Root Directory = `backend`): comandi d'avvio e healthcheck li porta `railway config apply` da `.railway/railway.ts`
5. **Configura variabili** (vedi sezione sopra). Punti chiave:
   - `DATABASE_URL`: copia dal plugin Postgres ma sostituisci prefisso → `postgresql+asyncpg://...`
   - `REDIS_URL`: copia il valore *interno* dal plugin Redis
   - `FRONTEND_URL` (backend): URL pubblico del service frontend (con `https://`, no slash finale)
   - `VITE_API_URL` (frontend): URL pubblico del backend (con `https://`)
6. **Niente dati demo in produzione**: gli account demo hanno password pubbliche, `SEED_DEMO` lì viene ignorato

### Migrations

Il comando d'avvio del backend (in `.railway/railway.ts`) esegue automaticamente:

```
alembic upgrade head && python bootstrap.py && uvicorn ...
```

`bootstrap.py` è idempotente: crea admin + BookingConfig se mancanti, e (se `SEED_DEMO=true`, solo in sviluppo) popola dati demo solo se la tabella servizi è vuota.

## Licenza

Codice proprietario: © 2026 Lorenzo Melchionna e New Style Hair S.r.l.
Semplificata, **tutti i diritti riservati**. Il repository è pubblico solo per
essere consultato: non è concessa nessuna licenza d'uso, e senza
autorizzazione scritta non si può usare, copiare, modificare o distribuire.
Il testo completo è in [`LICENSE`](LICENSE).
