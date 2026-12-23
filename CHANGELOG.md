# Changelog

Le versioni del gestionale New Style Hair. Il formato è
`MAGGIORE.MINORE.CORREZIONE` ([SemVer](https://semver.org/lang/it/)): una
correzione alza l'ultimo numero, una funzionalità nuova quello di mezzo, un
cambiamento incompatibile il primo.

Le voci le scrive `scripts/release.py prepare` dai commit di ogni rilascio;
vedi «CI e flusso di rilascio» in `CLAUDE.md`.

## [1.23.0] — 2026-12-23

### Novità

- il sito spiega a chi arriva dal QR cosa può fare, e gli errori su Sentry indicano il file sorgente

## [1.22.0] — 2026-12-23

### Novità

- lista d'attesa usabile, pagina Novità, orari sempre del salone e pagine più chiare
- la lista d'attesa avvisa davvero, chat a pagine, un'operazione ripetuta si riconosce

### Correzioni

- agenda più solida quando due persone agiscono insieme e calendario pubblico leggero
- accesso, link di reset, limiti e dati fuori misura più solidi

## [1.21.0] — 2026-12-23

### Novità

- gli avvisi non partiti si ritentano per un'ora, e l'appuntamento dice chi va chiamata

### Correzioni

- in chat il testo resta alla cliente giusta, e si vedono le risposte non arrivate
- una graffa sbagliata nelle Impostazioni non ferma più conferme e promemoria WhatsApp
- note e date di nascita delle clienti non finiscono più nei log
- una formula o un carattere strano nelle note non rompe più il file Excel

## [1.20.1] — 2026-12-22

### Correzioni

- la rete che cade per un attimo non butta più fuori, e uscire chiude tutte le schede
- il portale spiega quando un orario è appena stato preso o i giorni non si caricano
- conferme, rifiuti e annullamenti non riusciti si vedono, e In attesa elenca i servizi
- orari, servizi, assenze e listino mostrano se il salvataggio è riuscito o no
- le Impostazioni si salvano solo se caricate, e dicono se il salvataggio non riesce
- un errore di caricamento non sembra più un elenco vuoto o zero euro

## [1.20.0] — 2026-12-22

### Novità

- disattivando una persona si vede quanti appuntamenti le restano, e gli orari con la pausa si modificano
- avviso prima di mettere un appuntamento sopra un altro

### Correzioni

- le richieste senza risposta non bloccano più la cliente, e il codice arriva anche dal Wi-Fi del salone
- gli slot durano sempre mezz'ora, tolta la scelta dalle impostazioni

## [1.19.0] — 2026-12-22

### Novità

- storni in cassa, rimborso dei buoni e visite coperte da un buono

### Correzioni

- chi compra al banco rientra fra i clienti che hanno comprato un prodotto
- il codice dei buoni regalo non finisce nel registro accessi
- spese, assenze e straordinari chiedono conferma prima di eliminare

## [1.18.0] — 2026-12-22

### Novità

- schede eliminate da ripristinare, e «Cambia password» per collaboratori e clienti

### Correzioni

- accesso e registrazione dicono cosa è andato storto, senza perdere i dati scritti
- cambiare la password chiude anche le sessioni del sito, e le email valgono con qualsiasi maiuscola

## [1.17.2] — 2026-12-22

### Correzioni

- i messaggi a molte clienti partono una volta sola, con conferma e avanzamento
- alla registrazione valgono i dati di chi conferma il codice, e una scheda eliminata non torna in uso
- il portale non propone più orari già occupati da impegni fuori dalla mezz'ora

## [1.17.1] — 2026-12-22

### Correzioni

- carico e scarico rifiutano quantità zero o negative, e due insieme non si perdono

## [1.17.0] — 2026-12-21

### Novità

- in Team si vedono i telefoni collegati e si possono scollegare

### Correzioni

- con Redis fermo il gestionale e le prenotazioni non si bloccano più

## [1.16.1] — 2026-12-20

### Correzioni

- i collaboratori non vedono più il pulsante per creare una cliente
- le rotte di scheda, incasso e riepilogo entrano nel contratto dell'app
- la ricerca delle clienti trova un telefono scritto con gli spazi
- rifiuto, annullamento e spostamento pronti anche per WhatsApp

## [1.16.0] — 2026-12-20

### Novità

- la cliente riceve un'email se il salone rifiuta, annulla o sposta

### Correzioni

- le rotte del portale entrano nel contratto dell'app
- la modifica di un appuntamento entra nel contratto dell'app
- l'app legge i giorni di chiusura e ha il suo indirizzo

## [1.15.1] — 2026-12-20

### Correzioni

- sessioni dell'app più robuste dopo la rilettura
- il backend è pronto per l'app dello staff (sessioni, notifiche, versione minima)

## [1.15.0] — 2026-12-19

### Novità

- nel calendario si salta a una data qualsiasi

## [1.14.0] — 2026-12-14

### Novità

- avviso nel gestionale quando esce una versione nuova

## [1.13.0] — 2026-12-14

### Novità

- dashboard con i periodi passati (giorno, settimana, mese, anno)

## [1.12.2] — 2026-12-10

### Correzioni

- il server rifiuta gli appuntamenti nei giorni di chiusura del salone

## [1.12.1] — 2026-12-07

### Correzioni

- collaborator calendar now knows the salon's closed days

## [1.12.0] — 2026-12-07

### Novità

- email delivery status in the message log via Brevo webhook

## [1.11.0] — 2026-12-03

### Novità

- "Scrivici su WhatsApp" link on the client portal

## [1.10.5] — 2026-12-02

### Correzioni

- browser errors reach Sentry with a valid event id

## [1.10.4] — 2026-12-02

### Correzioni

- client search tolerates accents and misspelled names
- whole ids are no longer masked as phone numbers in logs
- seeded demo client can sign in to the portal
- collaborators no longer request an admin-only setting

## [1.10.3] — 2026-12-01

Solo manutenzione: documentazione, test, configurazione.

## [1.10.2] — 2026-11-29

Solo manutenzione: documentazione, test, configurazione.

## [1.10.1] — 2026-11-27

### Correzioni

- two calendar buttons in the confirmation, by calendar not device
- worker reads FRONTEND_URL from the backend

## [1.10.0] — 2026-11-27

### Novità

- confirmation email lets the client save the appointment to her calendar

## [1.9.0] — 2026-11-27

### Novità

- calendar readable without internet

## [1.8.0] — 2026-11-27

### Novità

- export appointments to Excel from the Appuntamenti page

## [1.7.6] — 2026-11-26

### Correzioni

- invalid end time in calendar shows a message instead of crashing

## [1.7.5] — 2026-11-23

### Correzioni

- admin top bar fits 1024px screens, logout reachable

## [1.7.4] — 2026-11-23

### Correzioni

- worker heartbeat so a stopped beat or stuck worker raises an alert

## [1.7.3] — 2026-11-23

### Correzioni

- mask personal data in logged tracebacks

## [1.7.2] — 2026-11-22

### Correzioni

- report production errors to Sentry without personal data

## [1.7.1] — 2026-11-22

### Correzioni

- serialize portal bookings per collaborator and day

## [1.7.0] — 2026-11-20

### Novità

- message log for every email and WhatsApp the system sends

### Correzioni

- pick salon closures on a calendar instead of from/to fields

## [1.6.0] — 2026-11-20

### Novità

- salon closures by date in Settings

## [1.5.7] — 2026-11-12

Solo manutenzione: documentazione, test, configurazione.

## [1.5.6] — 2026-11-12

### Correzioni

- deps: November frontend updates, and drop 16 packages never used
- deps: November Python updates, with the two fixes they needed

## [1.5.5] — 2026-11-12

Solo manutenzione: documentazione, test, configurazione.

## [1.5.4] — 2026-11-12

### Correzioni

- deps: bump fastapi to 0.162.5, pydantic to 2.14.3, pydantic-settings to 2.16.2

## [1.5.3] — 2026-11-11

### Correzioni

- working "forgot password" for the client portal

## [1.5.2] — 2026-11-11

Solo manutenzione: documentazione, test, configurazione.

## [1.5.1] — 2026-11-11

### Correzioni

- home-screen icons and web manifest for the portal

## [1.5.0] — 2026-11-11

### Novità

- send confirmations and reminders as free text inside the 24h window

## [1.4.7] — 2026-11-10

### Correzioni

- api: serve Swagger and the OpenAPI schema only in development

## [1.4.6] — 2026-11-10

Solo manutenzione: documentazione, test, configurazione.

## [1.4.5] — 2026-11-10

### Correzioni

- config: accept DATABASE_URL without the asyncpg driver

## [1.4.4] — 2026-11-06

### Correzioni

- chat: let the salon pick the client when a number is on several records

## [1.4.3] — 2026-10-22

### Correzioni

- deps: Pillow 13.0.0 and follow-redirects 1.16.1 for new advisories
- deps: drop unused zod, react-hook-form and @hookform/resolvers (zod GHSA-mrhx-c7xc-m3w5)
- deps: follow-redirects 1.16.2 (GHSA-mrwp-f3q8-3g9p)

## [1.4.2] — 2026-10-22

### Correzioni

- half-finished sign-ups no longer show as duplicate clients

## [1.4.1] — 2026-10-13

Solo manutenzione: documentazione, test, configurazione.

## [1.4.0] — 2026-10-13

### Novità

- clients can change or cancel a confirmed appointment, salon notified

## [1.3.2] — 2026-10-13

### Correzioni

- client portal session renews instead of failing with «Token non valido»

## [1.3.1] — 2026-10-09

### Novità

- sell products from Cassa, without an appointment

## [1.3.0] — 2026-10-08

### Novità

- sell products when checking out an appointment

## [1.2.5] — 2026-10-08

### Correzioni

- worker emails from noreply, admin address masked at boot

## [1.2.4] — 2026-10-08

Solo manutenzione: documentazione, test, configurazione.

## [1.2.3] — 2026-10-08

### Correzioni

- lists show every record, not just the first page

## [1.2.2] — 2026-10-06

### Correzioni

- calendar: an extra working day only changes its own collaborator's column

## [1.2.1] — 2026-10-06

### Correzioni

- calendar: extra working days start the grid early; portal never books past 19:00

## [1.2.0] — 2026-10-06

### Novità

- auth: rate limits per email address, phone shown and correctable on the WhatsApp code screen

## [1.1.0] — 2026-09-29

### Novità

- calendar: half-hour labels, grid 8–19, after-closing band 19–20 for the salon

## [1.0.0] — 2026-09-29

Prima versione numerata: il gestionale com'è in produzione a questa data.

### Novità

- Calendario per collaboratore (giorno, settimana, telefono) con stati,
  colori per servizio, servizio accanto all'orario, permessi e assenze
  disegnati, spostamento e ridimensionamento degli appuntamenti.
- «Incassa» dall'appuntamento (contanti o carta) e Cassa con incassi,
  spese, buoni regalo, prodotti e magazzino.
- Portale clienti: prenotazione con uno o più servizi, con account o senza
  (nome, cognome e codice WhatsApp), lista d'attesa, area personale.
- Registrazione con verifica di email e numero; collegamento automatico alle
  schede già esistenti per email o per numero e nome.
- Notifiche su WhatsApp dal numero del salone (conferme, promemoria,
  codici) e per email; chat WhatsApp nel gestionale con foto e vocali,
  avvisi all'arrivo di un messaggio.
- Clienti, collaboratori con ordine e orari, servizi, impostazioni, team e
  accessi, messaggi ai clienti.
