from celery import Celery
from celery.schedules import crontab
from celery.signals import setup_logging as celery_setup_logging, worker_init, worker_ready
from app.config import settings
from app.logging_config import setup_logging


@celery_setup_logging.connect
def _configura_log(**_kwargs):
    """Stesso formato dei log dell'API anche dentro il worker.

    Il worker è un processo a parte: non passa da `app/main.py`, quindi senza
    questo aggancio `setup_logging()` lì non verrebbe mai chiamata e i task
    scriverebbero col formato di Celery — cioè con un altro schema, in un
    servizio Railway diverso, e quindi non correlabili con il resto.

    Il segnale `setup_logging` va agganciato e non solo usato: quando ha un
    ricevitore, Celery rinuncia a configurare i log per conto suo. È il modo
    previsto per dire «ci penso io», invece di lasciare che sovrascriva.
    """
    setup_logging()


@worker_init.connect
def _avvia_sentry(**_kwargs):
    """Sentry anche nel worker: promemoria, auguri e notifiche girano qui, e
    sono proprio gli errori che nessuno vede. `worker_init` e non
    `worker_process_init`: col pool `solo` (vedi `worker-start.sh`) non ci
    sono processi figli, e quel segnale non arriverebbe mai."""
    from app.osservabilita import avvia_sentry
    avvia_sentry("worker")


@worker_ready.connect
def _conferma_sentry(**_kwargs):
    """La riga «Sentry attivo» del worker, scritta qui e non sopra.

    `worker_init` arriva prima che Celery configuri i log: la riga INFO di
    `avvia_sentry` lì si perde, e dai log di Railway non si capiva se nel
    worker Sentry fosse acceso. A worker pronto i log ci sono.
    """
    import logging
    from app.osservabilita import sentry_attivo
    if sentry_attivo():
        logging.getLogger("nsh").info("Sentry attivo", extra={"servizio": "worker"})


celery_app = Celery(
    "new_style_hair",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=["app.tasks.reminders"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Europe/Rome",
    enable_utc=True,
    # Accodare un task non deve poter bloccare una richiesta HTTP.
    #
    # Ogni `.delay()` dell'app è fire-and-forget dentro un `try/except`: se il
    # broker non c'è, la prenotazione o la vendita restano registrate e la
    # notifica salta. Ma con i default di Celery `.delay()` **ritenta** con
    # backoff prima di sollevare, quindi con Redis irraggiungibile la
    # richiesta resta appesa per decine di secondi — visto in locale
    # emettendo un buono regalo con Redis spento. L'eccezione arrivava, solo
    # troppo tardi per essere utile: alla cassa c'è qualcuno che aspetta.
    #
    # `task_publish_retry=False` fa fallire subito la pubblicazione, e i due
    # timeout limitano la connessione TCP. `task_ignore_result` toglie il
    # terzo: senza, ogni `.delay()` apre anche il canale dei risultati, che
    # ritenta per conto suo (misurato con Redis giù: da 19 secondi a oltre
    # tre minuti, contro sei). I risultati non li legge nessuno.
    task_publish_retry=False,
    task_ignore_result=True,
    broker_transport_options={
        "socket_connect_timeout": 2,
        "socket_timeout": 2,
    },
    # Vale per il worker all'avvio, non per chi pubblica: il worker deve
    # aspettare Redis, altrimenti un riavvio simultaneo dei due servizi lo
    # farebbe morire prima che il broker sia pronto. Impostarlo esplicitamente
    # toglie anche la deprecation che Celery 6 stampa a ogni boot.
    broker_connection_retry_on_startup=True,
    beat_schedule={
        # Every 15 min: check upcoming appointments and send reminders
        "send-reminders": {
            "task": "app.tasks.reminders.send_appointment_reminders",
            "schedule": crontab(minute="*/15"),
        },
        # Auguri alle 9, e un secondo giro alle 13 per chi è rimasta fuori.
        "send-birthday-greetings": {
            "task": "app.tasks.reminders.send_birthday_greetings",
            "schedule": crontab(hour="9,13", minute=0),
        },
        # Gli invii di massa rimasti a metà (worker riavviato, Redis giù).
        "riprendi-invii": {
            "task": "app.tasks.reminders.riprendi_invii",
            "schedule": crontab(minute="5-59/10"),
        },
        # Ogni notte: il registro dei messaggi tiene sei mesi, non di più.
        "pulisci-registro-messaggi": {
            "task": "app.tasks.reminders.pulisci_registro_messaggi",
            "schedule": crontab(hour=3, minute=30),
        },
        # Ogni notte: le sessioni dell'app chiuse o scadute da un mese.
        "pulisci-sessioni-app": {
            "task": "app.tasks.reminders.pulisci_sessioni_app",
            "schedule": crontab(hour=3, minute=40),
        },
        # Ogni notte: chi ha cominciato a registrarsi un mese fa e non ha finito.
        "pulisci-registrazioni": {
            "task": "app.tasks.reminders.pulisci_registrazioni",
            "schedule": crontab(hour=3, minute=45),
        },
        # Ogni notte: le richieste online rimaste senza risposta.
        "chiudi-richieste-scadute": {
            "task": "app.tasks.reminders.chiudi_richieste_scadute",
            "schedule": crontab(hour=3, minute=50),
        },
    },
)
