"""Il salone rifiuta, annulla o sposta: alla cliente arrivano email e WhatsApp.

Fino al 2026-12-20 non partiva niente: `send_booking_status_email` esisteva e
non la chiamava nessuno. Qui si prova il giro intero — rotta, compito, testo —
tranne la spedizione.
"""
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

import app.api.admin.appointments as rotte
from app.models.appointment import Appointment, AppointmentOrigin, AppointmentService, AppointmentStatus
from app.models.client import Client
from app.tasks.reminders import ATTESA_SPOSTAMENTO, _async_avvisa_cliente
from app.utils import email as email_util
from app.utils.notifications import NonConsegnato
from app.utils.tempo import istante
from tests.conftest import auth, giorno_lavorativo

pytestmark = pytest.mark.asyncio
S = AppointmentStatus


class _Motore:
    async def dispose(self):
        pass


@pytest.fixture
def posta(monkeypatch, session_factory):
    import app.database as database
    box = []

    async def finta(to, subject, html_body, **_):
        box.append((to, subject, html_body))

    monkeypatch.setattr(email_util, "send_email", finta)
    monkeypatch.setattr(database, "create_task_session_factory", lambda: (_Motore(), session_factory))
    return box


@pytest.fixture
def coda(monkeypatch):
    accodati = []
    monkeypatch.setattr(rotte, "_avvisa_cliente", lambda i, tipo, fra=0: accodati.append((i, tipo, fra)))
    return accodati


async def _smaltisci(coda):
    while coda:
        i, tipo, _ = coda.pop(0)
        await _async_avvisa_cliente(i, tipo)


def _fra(giorni, ora=10):
    from datetime import time
    return istante(giorno_lavorativo(datetime.now(timezone.utc) + timedelta(days=giorni)).date(), time(ora, 0))


@pytest_asyncio.fixture
async def giulia(db) -> Client:
    c = Client(first_name="Giulia", last_name="Prova", phone="+393331112223", email="giulia@example.com")
    db.add(c)
    await db.commit()
    return c


@pytest.fixture
def crea(db, giulia, collaborator, service):
    async def _crea(stato=S.confirmed, inizio=None, **extra):
        inizio = inizio or _fra(6)
        a = Appointment(
            client_id=extra.pop("client_id", giulia.id), collaborator_id=collaborator.id,
            start_time=inizio, end_time=inizio + timedelta(minutes=30), status=stato,
            origin=AppointmentOrigin.online, **extra,
        )
        db.add(a)
        await db.flush()
        db.add(AppointmentService(appointment_id=a.id, service_id=service.id, price_snapshot=20))
        await db.commit()
        return a
    return _crea


def _ora(m):
    from app.utils.tempo import ora_salone
    return ora_salone(m).strftime("%d/%m/%Y alle %H:%M")


async def _post(client, tokens, a, azione, motivo=None):
    r = await client.post(f"/api/admin/appointments/{a.id}/{azione}", json={"reason": motivo}, headers=auth(tokens))
    assert r.status_code == 200, r.text
    return r.json()


async def _sposta(client, tokens, a, inizio, **extra):
    r = await client.put(
        f"/api/admin/appointments/{a.id}", headers=auth(tokens),
        json={"start_time": inizio.isoformat(), "end_time": (inizio + timedelta(minutes=30)).isoformat(), **extra},
    )
    assert r.status_code == 200, r.text


async def test_richiesta_rifiutata(client, collab_tokens, crea, coda, posta):
    a = await crea(S.pending)
    await _post(client, collab_tokens, a, "reject", "Siamo in ferie")
    await _smaltisci(coda)
    [(a_chi, oggetto, corpo)] = posta
    assert a_chi == "giulia@example.com"
    assert "non accettata" in oggetto and _ora(a.start_time) in corpo
    assert "Siamo in ferie" in corpo and "/booking" in corpo


async def test_senza_motivo_non_si_scrive_motivo(client, collab_tokens, crea, coda, posta):
    await _post(client, collab_tokens, await crea(S.pending), "reject")
    await _smaltisci(coda)
    assert "Motivo" not in posta[0][2]


async def test_modifica_rifiutata_dice_che_il_posto_resta(client, collab_tokens, crea, coda, posta):
    vecchio = await crea(S.confirmed, _fra(6, 9))
    nuova = await crea(S.pending, _fra(8, 15), replaces_appointment_id=vecchio.id)
    await _post(client, collab_tokens, nuova, "reject")
    await _smaltisci(coda)
    [(_, oggetto, corpo)] = posta
    assert "resta" in oggetto
    assert f"Resta valido quello del {_ora(vecchio.start_time)}" in corpo
    assert _ora(nuova.start_time) in corpo


async def test_modifica_rifiutata_ma_l_originale_non_c_e_piu(client, collab_tokens, crea, coda, posta):
    """Non si promette un posto che non esiste."""
    vecchio = await crea(S.cancelled, _fra(6, 9))
    nuova = await crea(S.pending, _fra(8, 15), replaces_appointment_id=vecchio.id)
    await _post(client, collab_tokens, nuova, "reject")
    await _smaltisci(coda)
    assert "Resta valido" not in posta[0][2]


@pytest.mark.parametrize("azione", ["cancel", "reject"])
async def test_confermato_annullato(client, collab_tokens, crea, coda, posta, azione):
    a = await crea()
    await _post(client, collab_tokens, a, azione, "Sofia è malata")
    await _smaltisci(coda)
    [(_, oggetto, corpo)] = posta
    assert "annullato" in oggetto and _ora(a.start_time) in corpo and "Sofia è malata" in corpo


async def test_annullare_una_richiesta_e_un_rifiuto(client, collab_tokens, crea, coda, posta):
    """Mai confermata: «il tuo appuntamento è annullato» sarebbe falso."""
    await _post(client, collab_tokens, await crea(S.pending), "cancel")
    await _smaltisci(coda)
    assert "non accettata" in posta[0][1]


async def test_una_sola_email_anche_con_una_modifica_in_attesa(client, collab_tokens, crea, coda, posta):
    vecchio = await crea()
    await crea(S.pending, _fra(8), replaces_appointment_id=vecchio.id)
    await _post(client, collab_tokens, vecchio, "cancel")
    await _smaltisci(coda)
    assert len(posta) == 1


async def test_spostato(client, collab_tokens, crea, coda, posta):
    a = await crea(inizio=_fra(6, 9))
    prima, dopo = a.start_time, _fra(7, 16)
    await _sposta(client, collab_tokens, a, dopo)
    assert coda == [(a.id, "spostamento", ATTESA_SPOSTAMENTO)]
    await _smaltisci(coda)
    [(_, oggetto, corpo)] = posta
    assert _ora(dopo) in oggetto and _ora(prima) in corpo and _ora(dopo) in corpo


async def test_due_spostamenti_di_fila_un_email_sola(client, collab_tokens, crea, coda, posta):
    a = await crea(inizio=_fra(6, 9))
    prima, ultimo = a.start_time, _fra(7, 16)
    await _sposta(client, collab_tokens, a, _fra(6, 11))
    await _sposta(client, collab_tokens, a, ultimo)
    await _smaltisci(coda)
    [(_, _, corpo)] = posta
    assert _ora(prima) in corpo and _ora(ultimo) in corpo and _ora(_fra(6, 11)) not in corpo


async def test_rimesso_dov_era_nessuna_email(client, collab_tokens, crea, coda, posta):
    a = await crea(inizio=_fra(6, 9))
    prima = a.start_time
    await _sposta(client, collab_tokens, a, _fra(6, 11))
    await _sposta(client, collab_tokens, a, prima)
    await _smaltisci(coda)
    assert posta == []


async def test_spostato_di_nuovo_dopo_l_email(client, collab_tokens, crea, coda, posta):
    """Il secondo avviso parte dall'orario detto col primo."""
    a = await crea(inizio=_fra(6, 9))
    await _sposta(client, collab_tokens, a, _fra(6, 11))
    await _smaltisci(coda)
    await _sposta(client, collab_tokens, a, _fra(6, 14))
    await _smaltisci(coda)
    assert len(posta) == 2
    assert f"del {_ora(_fra(6, 11))}" in posta[1][2]


async def test_spostato_e_poi_annullato_prima_dell_email(client, collab_tokens, crea, coda, posta):
    """Le si dice annullato l'orario che conosce, non quello mai annunciato."""
    a = await crea(inizio=_fra(6, 9))
    prima = a.start_time
    await _sposta(client, collab_tokens, a, _fra(7, 16))
    await _post(client, collab_tokens, a, "cancel")
    await _smaltisci(list(reversed(coda)))
    [(_, oggetto, corpo)] = posta
    assert "annullato" in oggetto and _ora(prima) in corpo and _ora(_fra(7, 16)) not in corpo


async def test_cosa_non_avvisa(client, collab_tokens, crea, coda, posta):
    a = await crea(inizio=_fra(6, 9))
    # solo la durata, solo le note, lo stesso orario
    for dati in ({"end_time": (a.start_time + timedelta(hours=1)).isoformat()}, {"notes": "x"}, {"start_time": a.start_time.isoformat()}):
        r = await client.put(f"/api/admin/appointments/{a.id}", json=dati, headers=auth(collab_tokens))
        assert r.status_code == 200, r.text
    # una richiesta: avrà la sua conferma
    await _sposta(client, collab_tokens, await crea(S.pending), _fra(7, 16))
    assert coda == []


async def test_niente_per_il_passato(client, collab_tokens, crea, coda, posta):
    ieri = datetime.now(timezone.utc) - timedelta(days=1)
    await _post(client, collab_tokens, await crea(inizio=ieri), "cancel")
    await _post(client, collab_tokens, await crea(S.pending, ieri), "reject")
    await _smaltisci(coda)
    assert posta == []


async def test_senza_email(client, db, collab_tokens, crea, coda, posta):
    c = Client(first_name="Anna", last_name="Senza", phone="+393334445556")
    db.add(c)
    await db.commit()
    risposta = await _post(client, collab_tokens, await crea(client_id=c.id), "cancel")
    await _smaltisci(coda)
    assert posta == [] and risposta["client_has_email"] is False


async def test_la_risposta_dice_se_ha_l_email_ma_non_quale(client, collab_tokens, crea, coda):
    r = await _post(client, collab_tokens, await crea(), "cancel")
    assert r["client_has_email"] is True
    assert "giulia@example.com" not in str(r)


async def test_un_email_che_non_parte_non_rompe_niente(client, collab_tokens, crea, coda, posta, monkeypatch):
    async def rotta(*_a, **_k):
        raise RuntimeError("Brevo giù")
    monkeypatch.setattr(email_util, "send_email", rotta)
    a = await crea()
    await _post(client, collab_tokens, a, "cancel")
    with pytest.raises(NonConsegnato):
        await _async_avvisa_cliente(a.id, "annullamento")


async def test_la_coda_giu_non_impedisce_di_annullare(client, collab_tokens, crea, monkeypatch):
    from app.tasks import reminders

    def giu(*_a, **_k):
        raise ConnectionError("Redis giù")
    monkeypatch.setattr(reminders.avvisa_cliente, "apply_async", giu)
    assert (await _post(client, collab_tokens, await crea(), "cancel"))["status"] == "cancelled"


async def test_si_accoda_dopo_aver_salvato(client, collab_tokens, crea, monkeypatch):
    """Il worker legge da un'altra connessione: deve trovare lo stato nuovo."""
    import asyncio, concurrent.futures
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool
    from tests.conftest import TEST_DATABASE_URL
    visti = []

    def guarda(i, tipo, fra=0):
        async def stato():
            eng = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
            async with eng.connect() as c:
                v = (await c.execute(text("SELECT status, spostato_da FROM appointments WHERE id=:i"), {"i": i})).one()
            await eng.dispose()
            return v
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            visti.append(pool.submit(lambda: asyncio.run(stato())).result(timeout=15))

    monkeypatch.setattr(rotte, "_avvisa_cliente", guarda)
    a = await crea(inizio=_fra(6, 9))
    await _sposta(client, collab_tokens, a, _fra(7, 16))
    await _post(client, collab_tokens, a, "cancel")
    assert visti[0].spostato_da is not None and visti[1].status == "cancelled"


# ── WhatsApp ─────────────────────────────────────────────────────

MODELLI = ("RIFIUTO", "MODIFICA_RIFIUTATA", "ANNULLAMENTO", "SPOSTAMENTO")


@pytest_asyncio.fixture
async def wa(monkeypatch, posta, db, booking_config):
    """WhatsApp acceso e configurato, coi quattro template approvati."""
    booking_config.whatsapp_enabled = True
    await db.commit()
    from app.config import settings
    from app.utils import whatsapp
    inviati = []

    async def finto(numero, contenuto, **_):
        inviati.append((numero, contenuto))

    monkeypatch.setattr(whatsapp, "_invia", finto)
    for nome in ("ACCOUNT_SID", "AUTH_TOKEN", "WHATSAPP_FROM"):
        monkeypatch.setattr(settings, f"TWILIO_{nome}", "prova")
    for nome in MODELLI:
        monkeypatch.setattr(settings, f"TWILIO_TEMPLATE_{nome}", f"HX-{nome}")
    return inviati


def _letto(contenuto):
    """Il template e le parole che la cliente legge."""
    import json
    from app.utils import whatsapp
    nome = contenuto["ContentSid"].removeprefix("HX-")
    testo = whatsapp._compila(getattr(whatsapp, f"TESTO_APPROVATO_{nome}"), json.loads(contenuto["ContentVariables"]))
    assert "{{" not in testo
    return nome, testo


async def test_wa_rifiuto_senza_il_motivo(client, collab_tokens, crea, coda, posta, wa):
    a = await crea(S.pending)
    r = await _post(client, collab_tokens, a, "reject", "Siamo in ferie")
    await _smaltisci(coda)
    [(numero, contenuto)] = wa
    nome, testo = _letto(contenuto)
    assert numero == "+393331112223" and nome == "RIFIUTO" and len(posta) == 1
    assert testo.startswith("Ciao Giulia,") and _ora(a.start_time) in testo
    assert "ferie" not in str(contenuto)
    assert r["client_gets_whatsapp"] is True


async def test_wa_modifica_rifiutata(client, collab_tokens, crea, coda, wa):
    vecchio = await crea(S.confirmed, _fra(6, 9))
    nuova = await crea(S.pending, _fra(8, 15), replaces_appointment_id=vecchio.id)
    await _post(client, collab_tokens, nuova, "reject")
    await _smaltisci(coda)
    nome, testo = _letto(wa[0][1])
    assert nome == "MODIFICA_RIFIUTATA"
    assert f"al {_ora(nuova.start_time)}" in testo and f"quello del {_ora(vecchio.start_time)}" in testo


async def test_wa_spostato(client, collab_tokens, crea, coda, wa, collaborator):
    a = await crea(inizio=_fra(6, 9))
    await _sposta(client, collab_tokens, a, _fra(7, 16))
    await _smaltisci(coda)
    nome, testo = _letto(wa[0][1])
    assert nome == "SPOSTAMENTO" and len(wa) == 1
    assert f"al {_ora(_fra(7, 16))} con {collaborator.first_name} {collaborator.last_name}" in testo


async def test_wa_annullato_dice_l_orario_che_conosce(client, collab_tokens, crea, coda, wa):
    a = await crea(inizio=_fra(6, 9))
    prima = a.start_time
    await _sposta(client, collab_tokens, a, _fra(7, 16))
    await _post(client, collab_tokens, a, "cancel")
    await _smaltisci(list(reversed(coda)))
    [(_, contenuto)] = wa
    nome, testo = _letto(contenuto)
    assert nome == "ANNULLAMENTO" and _ora(prima) in testo


async def test_wa_anche_a_chi_non_ha_l_email(client, db, collab_tokens, crea, coda, posta, wa):
    c = Client(first_name="Anna", last_name="Senza", phone="+393334445556")
    db.add(c)
    await db.commit()
    r = await _post(client, collab_tokens, await crea(client_id=c.id), "cancel")
    await _smaltisci(coda)
    assert posta == [] and wa[0][0] == "+393334445556"
    assert (r["client_has_email"], r["client_gets_whatsapp"]) == (False, True)


async def test_wa_e_email_non_si_fermano_a_vicenda(client, collab_tokens, crea, coda, posta, wa, monkeypatch):
    from app.utils import whatsapp

    async def rotta(*_a, **_k):
        raise RuntimeError("giù")
    with monkeypatch.context() as m:
        m.setattr(email_util, "send_email", rotta)
        await _post(client, collab_tokens, await crea(), "cancel")
        await _smaltisci(coda)
        assert len(wa) == 1
    monkeypatch.setattr(whatsapp, "_invia", rotta)
    await _post(client, collab_tokens, await crea(), "cancel")
    await _smaltisci(coda)
    assert len(posta) == 1


@pytest.mark.parametrize("manca", MODELLI)
async def test_wa_senza_un_template_non_parte_niente(client, collab_tokens, crea, coda, posta, wa, monkeypatch, manca):
    """Nemmeno come testo libero: Twilio lo accetterebbe senza consegnarlo."""
    from app.config import settings
    monkeypatch.setattr(settings, f"TWILIO_TEMPLATE_{manca}", "")
    r = await _post(client, collab_tokens, await crea(), "cancel")
    await _smaltisci(coda)
    assert wa == [] and len(posta) == 1 and r["client_gets_whatsapp"] is False


async def test_wa_spento_dalle_impostazioni(client, db, collab_tokens, crea, coda, posta, wa, booking_config):
    booking_config.whatsapp_enabled = False
    await db.commit()
    r = await _post(client, collab_tokens, await crea(), "cancel")
    await _smaltisci(coda)
    assert wa == [] and len(posta) == 1 and r["client_gets_whatsapp"] is False


async def test_wa_se_ha_scritto_da_poco_testo_libero(client, db, collab_tokens, crea, coda, wa):
    from app.models.chat import Conversation
    db.add(Conversation(phone="+393331112223", last_inbound_at=datetime.now(timezone.utc)))
    await db.commit()
    a = await crea()
    await _post(client, collab_tokens, a, "cancel")
    await _smaltisci(coda)
    [(_, contenuto)] = wa
    assert contenuto["Body"].startswith("Ciao Giulia,") and _ora(a.start_time) in contenuto["Body"]


async def test_wa_lo_dicono_tutte_le_letture(client, collab_tokens, crea, wa, giulia):
    a = await crea(S.pending)
    h = auth(collab_tokens)
    base = "/api/admin/appointments"
    elenco = (await client.get(base, headers=h)).json()["items"]
    attesa = (await client.get(f"{base}/pending", headers=h)).json()
    uno = (await client.get(f"{base}/{a.id}", headers=h)).json()
    scheda = (await client.get(f"/api/admin/clients/{giulia.id}/appointments", headers=h)).json()
    assert all(x["client_gets_whatsapp"] is True for x in (elenco[0], attesa[0], uno, scheda[0]))
