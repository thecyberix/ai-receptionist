# Avela public line (`avela/`)

Телефонната линия на **Авела Системс**. Вместо контактна форма, посетителите на сайта се обаждат
на този номер, говорят с Авела и оставят данните си за връзка. След края на разговора екипът
получава имейл с номера на обаждащия се, началото, продължителността и пълната транскрипция.

## Как работи

1. Обаждането влиза през SIP trunk и LiveKit го изпраща към агента `avela-line`
   (виж `dispatch-rule.json`).
2. Авела пуска приветствието от `config.json` („Добър ден…“) и отговаря само с факти от `facts`
   и от текста на публичния сайт `site/index.html`. След приветствието не поздравява отново.
   Приветствието се записва веднъж в `avela/greetings/greeting.mp3` (с `greeting.json` метаданни)
   и при следващи обаждания се пуска от кеша. Ако гласът/текстът се промени или записът липсва,
   то се записва наново; при грешка Авела говори на живо и логва `greeting recording failed`.
   Кратките чести отговори (без имена, цифри и дати) се кешират автоматично в
   `avela/standard_messages/avela-line/*.wav` и се преизползват при следващи обаждания.
3. Приема, че обаждащият се се интересува от Авела (тя е единственият продукт), и събира данните
   за проекта едно по едно: име, име и тип на бизнеса, удобно време за връщане на обаждането, какво
   очаква да върши Авела и приблизителен брой очаквани обаждания.
   - Номерът се взима автоматично от SIP (`sip.phoneNumber`); ако е скрит (или в текстов чат),
     Авела иска номер и го потвърждава. В транскрипта номерът е с цифри (напр. `0889 295 427`),
     а за гласа `pronunciation.py` го произнася на групи с правилно „и“ (`29` -> „двадесет и девет“,
     а не „двадесет, девет“). Същият модул подава името към TTS като „АвЕла“ (ударение на второто е,
     avEla), докато в текста и имейлите остава „Авела“.
   - Името, бизнесът и номерът се потвърждават **веднъж, заедно**, в едно кратко изречение.
     Останалите отговори не се потвърждават и не се повтарят.
   - Накрая Авела казва, че екипът ще се свърже в удобното време, без пълен recap.
4. Когато разговорът приключи (обаждащият се сбогува или потвърди, че няма друго), Авела извиква
   инструмента `end_call`, казва едно кратко сбогуване и затваря стаята; в console режим и локалният
   CLI изход се затваря автоматично.
   Разговорът има и твърд лимит от **5 минути** (`MAX_CALL_SECONDS`, максимум 300 сек.). При изтичане
   Авела казва съобщението за лимита (`time_limit`), след което goodbye съобщението (`goodbye`) и
   затваря стаята. `mailer.py` изпраща имейл до `EMAIL_TO` с номера, началото, продължителността и
   пълната транскрипция.
5. Всеки номер може да се обади най-много **2 пъти на ден** (Europe/Sofia). Броячът е в SQLite
   `avela/.state/calls.sqlite3` (игнориран от git). При трето обаждане Авела казва
   `limit_reached` и затваря. Скритите номера и console режимът не се броят.
6. Ако SMTP не успее след 3 опита, имейлът се записва в `avela/unsent/*.eml` (папката е игнорирана
   от git). На managed hosting файлът не е траен — настройте надежден SMTP.

Агентът има само инструмента `end_call` (за затваряне след сбогом), не записва обаждания във файл
и не обещава цени или срокове.
Транскрипцията е автоматична; в имейла има напомняне имената и номерата да се проверят.
Логовете включват `call started`, `greeting recorded` / `greeting replayed from cache`,
`standard message recorded` / `standard message replayed`, `daily call limit reached` и грешките
при имейл/стая. Кешовете `greetings/` и `standard_messages/` са игнорирани от git.
Контекстът от сайта се чете автоматично от `site/index.html` при стартиране на агента (веднъж на
процес), така че промени в текстовете на сайта стават достъпни за Авела след рестарт.

## Настройка

```powershell
Copy-Item avela\.env.example avela\.env.local
```

Попълнете `avela/.env.local`:

- **LiveKit** — за локален `agent.py console` оставете `LIVEKIT_URL`, `LIVEKIT_API_KEY` и
  `LIVEKIT_API_SECRET` празни. За `agent.py dev` / `start` и телефонни обаждания попълнете отделен
  LiveKit проект за публичната линия (не проекта, който обслужва клиентите ви). Ако `LIVEKIT_URL`
  е празен, console режимът стартира без LiveKit; ако е зададен placeholder без ключове, LiveKit
  връща `either token, or api_key and api_secret, must be set`.
- **ElevenLabs** — `ELEVENLABS_API_KEY` (приема се и `ELEVEN_API_KEY`).
- **LLM** — `core.receptionist.build_llm` по подразбиране иска `LLM_PROVIDER=openai` и `OPENAI_API_KEY`
  (или `LLM_PROVIDER=anthropic` + `ANTHROPIC_API_KEY`, или `LLM_PROVIDER=cursor` + `CURSOR_API_KEY`).
- **Имейл** — `EMAIL_FROM`, `EMAIL_TO`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`,
  `SMTP_SECURITY` (`starttls` за 587, `ssl` за 465).
- `AGENT_NAME=avela-line`, `MAX_CALL_SECONDS=300` (таван 300), `MAX_CALLS_PER_DAY=2`,
  по избор `CALL_LIMIT_DB` (по подразбиране `avela/.state/calls.sqlite3`).

След това отворете `avela/config.json`:

- `voice_id` е зададен в `avela/config.json` (може да го смените с друг ElevenLabs voice ID);
- прегледайте `greeting`, `time_limit`, `goodbye`, `limit_reached` и `facts` — това са единствените
  факти извън сайта, които Авела може да казва;
- `keyterms` помага на разпознаването на „Авела“.

## Локален тест

```powershell
# От корена на проекта; първо са попълнени avela/.env.local и voice_id.
# Console режимът работи без LiveKit ключове, стига LIVEKIT_URL да е празен.
.\.venv\Scripts\python.exe avela\agent.py console
# или просто (без subcommand): .\.venv\Scripts\python.exe avela\agent.py
```

В console режим няма телефонен номер, затова Авела ще поиска номер за връзка. След края на
разговора ще опита да изпрати имейл през настроения SMTP; ако SMTP липсва/не работи, ще видите
`.eml` файл в `avela/unsent/`. За `agent.py dev` / `start` (реални обаждания през SIP) LiveKit
ключовете в `avela/.env.local` са задължителни.

## Текстов чат

Ако нямате микрофон/слушалки или искате бързо да тествате поведението, пуснете текстов чат със
същите инструкции, факти и LLM като телефонната линия (без LLM инструменти):

```powershell
.\.venv\Scripts\python.exe avela\chat.py
.\.venv\Scripts\python.exe avela\chat.py --email
```

- В текстов режим няма SIP номер, затова Авела ще поиска телефон за връзка.
- Отговаря и с информацията от публичния сайт (`site/index.html`), както телефонният агент.
- Чатът се затваря автоматично, щом Авела каже сбогом (както `end_call` в prod), или с
  `изход` / `quit` / `exit`.
- При смесен език в отговора (напр. случайна английска дума) чатът прави един повторен опит с
  допълнителна инструкция и после чисти текста чрез `avela/text.py`.
- С `--email` след края разговорът се изпраща до `EMAIL_TO` във формата на имейл след обаждане
  (номер: „Текстов чат (без номер)“); при неуспех се записва `.eml` в `avela/unsent/`.
- Без `--email` нищо не се изпраща или записва.

Бърза проверка на имейл текста без изпращане:

```powershell
.\.venv\Scripts\python.exe -c "from avela import mailer; from datetime import datetime; m=mailer.build_email(sender='a@b.c', recipient='d@e.f', caller='0880000000', started=datetime.now(), duration_s=65, transcript=[('assistant','Здравейте'),('user','Искам демо')]); print(m['Subject'])"
```

## Свързване с телефонен номер

1. Създайте inbound SIP trunk в LiveKit за номера, който ще е публичната линия на Авела.
2. В `avela/dispatch-rule.json` заменете `PUT_YOUR_INBOUND_TRUNK_ID_HERE` с ID на trunk-а и го
   приложете/създайте през LiveKit CLI или dashboard. `room_config.agents[].agent_name` трябва да е
   `avela-line` и да съвпада с `AGENT_NAME` в `.env.local`.
3. Насочете телефонния номер към trunk-а.
4. Стартирайте агента срещу проекта:

```powershell
.\.venv\Scripts\python.exe avela\agent.py dev      # разработка
.\.venv\Scripts\python.exe avela\agent.py start    # продукция / process manager
```

## Файлове

```
avela/
  agent.py            LiveKit агент: приемане на обаждането, лимити, имейл след затваряне
  chat.py             текстов чат в терминала (затваря се при сбогом; --email за имейл след чата)
  text.py             изчиства случайни английски думи/смесен шрифт; разпознава сбогуване
  instructions.py     общи инструкции + контекст от site/index.html
  greeting_cache.py   записва приветствието веднъж в greetings/ и го пуска от кеша
  standard_messages.py кеш за кратките чести отговори (standard_messages/avela-line/)
  pronunciation.py    TTS трансформации: „Авела“ -> „АвЕла“ (ударение на е) и цифри -> думи с „и“
  call_limit.py       дневен лимит 2 обаждания на номер (SQLite)
  mailer.py           build_email() + send_email() (само стандартна библиотека)
  config.json         voice_id, keyterms, greeting, goodbye, facts
  dispatch-rule.json  шаблон за SIP dispatch rule (room_prefix: avela-, agent_name: avela-line)
  .env.example        примерни настройки (копира се като .env.local)
  README.md           този файл
```

## Сайт и номер

Контактната секция на сайта (`site/index.html`) вече не е форма, а покана да се обадиш на Авела.
В нея и в хедъра/hero секцията стои примерният номер **`088 000 0000`** (`tel:0880000000`).
Сменете го с реалния номер на публичната линия:

```powershell
rg "000 0000|0880000000" site/
```

Сайтът не изпраща имейли и не съхранява контактни данни — всичко се случва в телефонния разговор.
