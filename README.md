# tgllm: chat Telegram con molti modelli gratuiti

Un bot Telegram che inoltra i messaggi a modelli in cloud (NVIDIA NIM, Groq, OpenRouter, Gemini)
con **failover automatico**: se un modello da' 429 o errore, passa al successivo.

## Installazione (Linux + Docker)

1. **Bot Telegram:** scrivi a @BotFather, `/newbot`, copia il token.
2. **Chiavi gratuite** (anche solo una per iniziare):
   - NVIDIA: https://build.nvidia.com
   - Groq: https://console.groq.com/keys
   - OpenRouter: https://openrouter.ai/keys
   - Gemini: https://aistudio.google.com/apikey
3. **Compila `keys.env`:** e' l'unico file con segreti (token Telegram + tutte le chiavi API).
   Le opzioni (contesto, lunghezza risposte, ecc.) stanno in `settings.env`.
   ```bash
   nano keys.env
   ```
4. **Scopri il tuo ID Telegram:** avvia il bot (passo 5), scrivigli `/id`, copia il numero in
   `ALLOWED_USER_IDS` dentro `keys.env`, poi `docker compose restart`.
5. Avvia:
   ```bash
   mkdir -p data && sudo chown 1000:1000 data
   docker compose up -d --build
   docker compose logs -f
   ```

Senza Docker: `python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt && python -m bot.main`

## Modalita' amici (chat di gruppo)
Con `/amici on` ogni modello diventa un personaggio (nome, emoji, carattere in `friends.yaml`) e
**tutti rispondono nella stessa chat**, leggendo cio' che dicono gli altri e commentandolo.
- `@nome` (es. `@Giulia che ne pensi?`) chiama solo quell'amico.
- `/giri 2` fa rispondere gli amici anche tra loro (max 3 giri).
- `/amici off` torna alla chat con un solo modello; `/new` azzera la conversazione.
- Se il modello di un amico e' offline o ha finito la quota, quell'amico salta il turno.
- **Quota:** ogni messaggio costa fino a (amici x giri) richieste API. Con OpenRouter `:free` (50/giorno)
  si finisce in fretta: tieni pochi amici o usa `@nome`.
- Tutta la conversazione viene inviata a ogni provider coinvolto.

### Un bot Telegram per ogni amico (foto e nome diversi)
Cosi' nel gruppo ogni amico appare con la sua foto. Servono 1 bot principale + 1 bot per amico.
1. **Per ogni amico:** @BotFather -> `/newbot` (nome "Giulia", username unico, es. `giulia_tuonome_bot`),
   copia il token in `keys.env` (`FRIEND_TOKEN_GIULIA=...`).
2. **Foto:** `pip install pillow && python -m tools.make_avatars` crea avatar originali in `avatars/`.
   Caricali con @BotFather -> `/setuserpic` -> scegli il bot. Puoi usare altre immagini a tua scelta
   (i loghi dei provider sono marchi dei rispettivi proprietari: scaricali dai loro siti se vuoi usarli).
3. **Bot principale:** @BotFather -> `/mybots` -> bot principale -> Bot Settings -> Group Privacy -> **Turn off**
   (altrimenti in un gruppo non vede i tuoi messaggi). Se non funziona, rimuovilo dal gruppo e riaggiungilo.
4. **Gruppo:** crea un gruppo Telegram e aggiungi il bot principale e tutti i bot degli amici.
5. Riavvia (`docker compose restart`), nel gruppo scrivi `/amici on` e poi parla. Gli amici rispondono col
   loro nome e la loro foto. Solo i bot "amici" con token parlano col proprio account; gli altri passano dal bot principale.
- Solo gli ID in `ALLOWED_USER_IDS` possono far parlare i bot, anche nel gruppo.
- Gli amici non "ascoltano" il gruppo: li coordina il bot principale (per questo e' lui che deve vedere i messaggi).

## Aggiornare i modelli
Gli ID dei modelli gratuiti cambiano spesso. Elenca quelli disponibili e correggi `models.yaml`:
```bash
docker compose run --rm tgllm python -m tools.list_models qwen
```
Se il provider risponde HTTP 404 il modello viene messo in pausa per 10 minuti (vedi `/status`).
Gli errori di richiesta (400/413/422), che possono dipendere dal contesto o dai parametri,
fanno passare al modello successivo senza sospendere quello precedente. Una chiave non
autorizzata (401) sospende invece tutti i modelli di quel provider per un'ora.

## Comandi
`/models` · `/model <nome|auto>` · `/new` · `/status` · `/id`

## Sicurezza e privacy
- Le richieste AI e i comandi di gestione sono riservati agli ID in `ALLOWED_USER_IDS`,
  in chat privata e nei gruppi. `/id` e il messaggio iniziale di accesso sono pubblici.
- Nei gruppi cronologia e preferenze sono condivise per chat: le risposte sono visibili
  a tutti i membri. Solo i messaggi degli utenti autorizzati entrano nella cronologia.
- Non ha strumenti: non esegue comandi sul server. Non aggiungerne senza un'allowlist rigida.
- I provider gratuiti possono addestrarsi sui tuoi prompt: niente dati sensibili.
- Token e chiavi stanno in `keys.env` (gia' nel `.gitignore`): non condividerlo e non committarlo.
- SQLite conserva per ogni chat fino a `STORED_MESSAGES` messaggi per modalita' (200 di default),
  eliminando i piu' vecchi a ogni nuova scrittura. Le chat gia' presenti vengono ridotte
  quando ricevono nuovi messaggi; `/new` cancella entrambe le cronologie della chat.
  Questo limite non e' una scadenza temporale e non cancella le copie presso i provider o nei backup.

## Robustezza e configurazione
- Chat diverse possono avanzare contemporaneamente (`CONCURRENT_CHATS=8`); messaggi e
  comandi della stessa chat vengono elaborati in ordine. Gli edit vengono ignorati.
- `REQUEST_TIMEOUT=45` limita ogni chiamata; `REPLY_TIMEOUT=90` limita l'intera catena
  di failover; `FRIENDS_TIMEOUT=180` limita il turno completo degli amici, inclusi gli invii.
  Alla scadenza degli amici le risposte gia' ottenute restano nella cronologia.
- Il contesto rispetta sia `HISTORY_MESSAGES=20` sia `HISTORY_CHARS=24000` (system incluso).
  Vengono rimossi i messaggi piu' vecchi. Se il messaggio corrente non entra nel budget,
  il bot chiede di accorciarlo senza inviarlo ai provider. Il limite e' in caratteri:
  non garantisce di rispettare la finestra token di ogni modello.
- I messaggi in modalita' singola vengono salvati insieme alla risposta, solo se la richiesta
  riesce. In modalita' amici resta anche il messaggio dell'utente quando gli amici sono offline.
- I 429 rispettano `Retry-After` (secondi o data HTTP, massimo 24 ore); le pause sono
  mantenute in memoria e si azzerano al riavvio. Non vengono registrati i corpi degli errori API.
- Al riavvio gli aggiornamenti Telegram pendenti non vengono scartati. Non c'e' una garanzia
  di elaborazione esattamente una volta in caso di arresto improvviso durante una risposta.
- Le impostazioni numeriche devono essere interi positivi. Riavvia il bot dopo aver cambiato
  configurazione; per le modifiche al codice Docker richiede `docker compose up -d --build`.

## Limiti noti
- Quote gratuite: NVIDIA ~40 richieste/min; OpenRouter `:free` 20/min e 50/giorno (1.000 dopo 10 $ di crediti);
  Groq per modello. La catena serve a distribuire il carico.
- Niente streaming, immagini o ricerca web (vedi idee sotto).
- Gli amici rispondono in sequenza per poter leggere gli interventi precedenti.
- SQLite e le pause in memoria sono pensati per una singola istanza del bot.

## Test automatici
I test non usano token reali e simulano le risposte HTTP dei provider:
```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```
La workflow GitHub Actions esegue gli stessi test con Python 3.12 e 3.14.

## Idee per i prossimi passi
Streaming (modificare il messaggio man mano), supporto immagini con un modello vision, ricerca web,
messaggi vocali (Whisper su Groq), comando `/system` per cambiare personalita'.

## Git / GitHub
`keys.env` e' nel `.gitignore` e **non** va mai committato. Nel repo c'e' `keys.env.example` (vuoto):
dopo il clone su un nuovo server fai `cp keys.env.example keys.env` e compilalo.
