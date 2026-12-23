# Messaggi — New Style Hair

Come partono email, WhatsApp e notifiche ai telefoni, e cosa serve per
rimetterli in piedi. Aggiornata il 2026-12-23.

## Cosa parte, e quando

| Evento | Quando | A chi | Canali |
|---|---|---|---|
| Conferma | il salone crea o conferma un appuntamento | cliente | email, WhatsApp |
| Promemoria | `whatsapp_reminder_hours` prima (giro ogni 15 minuti) | cliente | email, WhatsApp |
| Rifiuto, annullamento, spostamento | subito; lo spostamento dopo 3 minuti | cliente | email, WhatsApp |
| Altro orario proposto | subito | cliente | email |
| Posto libero (lista d'attesa) | quando il salone preme «Avvisa» | cliente | email; WhatsApp solo in finestra |
| Compleanno | alle 9, con un secondo giro alle 13 per chi è rimasta fuori | cliente | email |
| Messaggio a molte | pagina Messaggi | gruppo scelto | a scelta |
| Codici di verifica | registrazione, prenotazione senza account | cliente | email, WhatsApp |
| Reset password | richiesta della cliente | cliente | email |
| Prenotazione, modifica, annullamento dal portale | subito | admin e collaboratore | email, telefoni |

Ogni evento prova tutti i canali disponibili, e un canale fallito non ferma
l'altro. Un appuntamento già passato non manda niente.

## Dove sta il codice

- `app/utils/notifications.py`: cosa mandare a chi. Tutto passa da qui.
- `app/utils/email.py`, `app/utils/whatsapp.py`: i testi e l'invio.
- `app/tasks/reminders.py`: i compiti del worker. `app/tasks/celery_app.py`: gli orari.
- `app/services/registro.py`: il registro dei messaggi. Chi manda dichiara il
  tipo (`with invio("conferma", …)`), chi spedisce scrive la riga.
- `app/services/invii.py`: i messaggi a molte clienti, una volta sola a ognuna.
- `app/services/push.py`: notifiche ai telefoni (Expo per Android, web push per iPhone).

## Quando non arriva

- **Avvisi e conferme**: fino a cinque tentativi in un'ora.
- **Promemoria**: sei tentativi, ogni volta aspettando il doppio, poi ci si
  arrende. In agenda compare «non le è arrivato»: va chiamata.
- L'esito lo dicono Twilio (`/api/public/whatsapp/stato`) e Brevo
  (`/api/public/email/stato`), e si legge nella pagina **Registro messaggi**.
  Il registro tiene sei mesi.

## WhatsApp: i template non sono facoltativi

Un messaggio che parte dal salone vuole un **template approvato da Meta**. Il
testo libero arriva solo a chi ha scritto al salone nelle ultime 24 ore: fuori
da quella finestra Twilio lo accetta e la consegna fallisce dopo, con l'errore
63016.

I template si creano su Twilio (Content Template Builder) e l'id `HX…` va nella
variabile corrispondente. Vuota, quell'avviso non parte su WhatsApp.

| Variabile | Messaggio |
|---|---|
| `TWILIO_TEMPLATE_CONFERMA` | conferma |
| `TWILIO_TEMPLATE_PROMEMORIA` | promemoria |
| `TWILIO_TEMPLATE_VERIFICA` | codici |
| `TWILIO_TEMPLATE_RIFIUTO` | richiesta non accettata |
| `TWILIO_TEMPLATE_MODIFICA_RIFIUTATA` | modifica non accettata, resta il vecchio orario |
| `TWILIO_TEMPLATE_ANNULLAMENTO` | annullato dal salone |
| `TWILIO_TEMPLATE_SPOSTAMENTO` | spostato |

I quattro avvisi (rifiuto, modifica, annullamento, spostamento) si accendono
solo quando ci sono tutti e quattro. L'ordine delle variabili `{{1}}`, `{{2}}`
è quello usato in `whatsapp.py`: un template cambiato va cambiato anche lì.

## Le altre variabili

| Variabile | A cosa serve |
|---|---|
| `BREVO_API_KEY` | invio delle email (senza, si usa SMTP; senza nemmeno quello, non partono) |
| `BREVO_WEBHOOK_TOKEN` | segreto del webhook con cui Brevo comunica gli esiti |
| `EMAILS_FROM_EMAIL`, `EMAILS_FROM_NAME` | mittente; il dominio va autenticato su Brevo |
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_FROM` | WhatsApp |
| `TWILIO_STATUS_CALLBACK_URL` | dove Twilio comunica gli esiti: l'URL esatto, perché è quello che firma |
| `FRONTEND_URL`, `API_URL` | i link dentro i messaggi |
| `EXPO_ACCESS_TOKEN`, `VAPID_PRIVATE_KEY`, `VAPID_PUBLIC_KEY` | notifiche ai telefoni |

Backend e worker devono avere le stesse: quasi tutto parte dal **worker**. In
produzione stanno in `.railway/railway.ts`.

Senza credenziali non parte niente e nei log resta un avviso. In sviluppo è il
modo normale di lavorare.

## Il worker

Un servizio a parte, dallo stesso codice (`backend/`), con `sh worker-start.sh`:
esegue i compiti e tiene gli orari. Senza, conferme, promemoria, avvisi e
messaggi a molte restano in coda. **Uno solo**: due manderebbero ogni
promemoria programmato due volte in coda.

A ogni giro dei promemoria chiama `HEARTBEAT_URL`: se smette, arriva un allarme.
