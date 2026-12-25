# AI receptionist: layout

    core/                shared agent logic (prompt, STT/TTS/LLM wiring, Bulgarian output): used by BOTH
      receptionist.py    shared prompt builder, provider/speech wiring, Receptionist agent
      bulgarian.py       Bulgarian-only speech checks and foreign-script cleanup
      pronunciation.py   shared pronunciation dictionary and stress-marked spoken text helpers
      cursor_llm.py      shared Cursor LLM adapter (custom tools are injected by prod)
    prod/                production: real dental clinics by phone (SIP) and text chat
      agent.py           entrypoint with calendar, cancellation, requests, callback email, end_call
      chat.py            production terminal chat using the same tools and instructions
      config.py          prod/.env.local, doctor/greeting config, working-hours overrides
      clinics.json       real clients
      google_calendar.py live Google Calendar availability and bookings
      dentist_email.py   callback email to the dentist + callbacks.jsonl
      storage.py         requests.jsonl
      greeting_cache.py  recorded greeting cache
      standard_messages.py cached standard replies
      pronunciation.py   ElevenLabs pronunciation dictionary
      calendar_setup.py  one-time Google Calendar authorization
      .env.example       PRODUCTION LiveKit project + ElevenLabs key + calendar + SMTP
    demo/                public browser demo of fictional businesses
      agent.py           entrypoint with in-memory booking, cancellation, staff relays + end_call
      chat.py            terminal text chat with the same in-memory booking, cancellation and staff relays
      booking.py         in-memory availability, bookings, cancellations and staff relays
      pronunciation.py   Bulgarian stress fixes for demo speech
      config.py          shared demo personas, rules, goodbye detection and limits
      personas.json      demo dental / hotel / salon / restaurant
      .env.example       DEMO LiveKit project + a different ElevenLabs key/account
      server/            token server: invites, daily limits, concurrency guard
    avela/               Avela Systems' own public phone line (sales and contact calls)
      agent.py           phone agent: answers questions about Avela, collects setup details, ends the call
      chat.py            terminal text chat (closes on goodbye; --email sends it after chat)
      text.py            Bulgarian reply cleanup + goodbye detection
      instructions.py    shared prompt + context read from site/index.html
      greeting_cache.py  records the greeting once (greetings/) and replays it from cache
      standard_messages.py caches short common replies (standard_messages/)
      pronunciation.py   TTS: "Авела" -> "АвЕла" (avEla) and digits -> words with "и" (29 -> двадесет и девет)
      call_limit.py      per-number daily limit (2 calls/day, SQLite in avela/.state/)
      config.json        voice_id, greeting, time_limit, goodbye, limit_reached, facts
      mailer.py          builds and sends the after-call email with caller number + transcript
      dispatch-rule.json SIP dispatch rule template (agent_name: avela-line)
      .env.example       separate LiveKit project + ElevenLabs + LLM + SMTP settings
      README.md          line setup, email delivery and deployment notes
    site/                public marketing website: four prerecorded demo calls, phone CTA
      index.html         landing page in Bulgarian (responsive, no CDN dependencies)
      assets/audio/      Ангел (dental), Георги (hotel), Милена (salon), Йоана (restaurant)
      assets/images/     persona portraits + square avatars (generated with Gemini)
      server.mjs         zero-dependency static server + /api/health
      tools/             dialogue scripts, demo audio + persona image generators, brand assets
      README.md          site setup, replacing recordings, phone number placeholder, deployment notes

Separation rules: different LiveKit projects, different ElevenLabs keys (ideally accounts),
different agent names (`dentist-receptionist`, `receptionist-demo`, `avela-line`), different env files
(`prod/.env.local`, `demo/.env.local`, `demo/server/.env`, `avela/.env.local`).
Production never exposes a public token endpoint, and the demo has no production tools,
calendar access, email, or stored personal data; its bookings, cancellations and staff
relays live only in memory for the current call or chat. The Avela line has only the
`end_call` tool: it shares the facts in `avela/config.json` and the website, collects setup
details, and emails the caller number and transcript to the team after the call.

Run locally (from this folder):

    .\.venv\Scripts\python.exe prod\agent.py console   # production voice agent in your terminal
    .\.venv\Scripts\python.exe prod\chat.py            # production text chat
    .\.venv\Scripts\python.exe prod\calendar_setup.py --check

    # Set DEFAULT_PERSONA=demo-dental in demo/.env.local first:
    .\.venv\Scripts\python.exe demo\agent.py console   # fictional demo in your terminal
    .\.venv\Scripts\python.exe demo\agent.py demo-hotel # demo console with another persona
    .\.venv\Scripts\python.exe demo\chat.py            # demo text chat (DEFAULT_PERSONA)
    .\.venv\Scripts\python.exe demo\chat.py demo-hotel # demo text chat with another persona
    .\.venv\Scripts\python.exe demo\agent.py dev       # connect to the demo LiveKit project

    cd demo\server
    npm install
    npm test
    npm start

    # Copy avela/.env.example to avela/.env.local, set voice_id in avela/config.json:
    .\.venv\Scripts\python.exe avela\agent.py console  # Avela public line in your terminal
    .\.venv\Scripts\python.exe avela\agent.py dev      # connect to the Avela line LiveKit project
    .\.venv\Scripts\python.exe avela\chat.py           # Avela text chat (--email sends it after chat)

    cd site
    npm start            # website at http://localhost:4173
    npm test             # server tests (no install step needed)

See `site/README.md` for the site structure, replacing the four prerecorded conversations,
the phone number placeholder and deployment notes. See `avela/README.md` for the public
Avela line: voice, LiveKit/SIP dispatch, LLM and after-call email settings.

Optional conversation recording:

    Set RECORD_CONVERSATIONS=true in demo/.env.local or prod/.env.local.
    Stereo Ogg audio recordings are saved locally under demo/recordings/ or
    prod/recordings/ (override the folder with RECORDINGS_DIR).
