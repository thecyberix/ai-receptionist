# Авела — сайт и демо разговори

Публичен маркетинг сайт за AI рецепциониста, с четири предварително записани демо обаждания:

| # | Асистент | Бизнес | Аудио |
|---|----------|--------|-------|
| 01 | Ангел | Дентален кабинет „Светла усмивка“ | `assets/audio/angel-dental.mp3` |
| 02 | Георги | Хотел „Златна река“ | `assets/audio/georgi-hotel.mp3` |
| 03 | Милена | Салон „Лавандула“ | `assets/audio/milena-salon.mp3` |
| 04 | Йоана | Ресторант „Тихата градина“ | `assets/audio/yoana-restaurant.mp3` |

Сайтът е самостоятелен, без външни CDN зависимости: шрифтовете (Unbounded, Onest, Literata, SIL OFL),
стиловете, скриптовете, аудиото и портретите на персоните са в `site/`.

Всяка персона има собствен портрет в бизнеса, който представлява — Ангел в денталния кабинет,
Георги в хотелското лоби, Милена в салона и Йоана на ресторантската тераса. Портретите се
използват както в секцията „Персоните“, така и като аватари в демо плейъра и hero картата.

## Стартиране

```powershell
cd site
npm start          # http://localhost:4173
npm test           # интеграционни тестове за сървъра (без npm зависимости)
```

`npm start` пуска `server.mjs` — малък Node сървър без зависимости. Той:

- сервира `index.html`, `css/`, `js/` и `assets/` (с byte-range заявки за MP3 търсене);
- приема формата за контакт на `POST /api/contact`;
- записва запитванията в `data/contact-requests.jsonl` (папката е игнорирана от git);
- по избор препраща всяко запитване към `CONTACT_WEBHOOK_URL` (JSON POST).

Без Node сървър страницата работи като статичен сайт. Тогава формата отваря имейл клиента с
попълнено съобщение до `hello@avela.bg`, а аудио плейърът работи директно от файловете.

### Настройки на сървъра

| Променлива | По подразбиране | Описание |
|------------|-----------------|----------|
| `PORT` | `4173` | Порт |
| `HOST` | `0.0.0.0` | Адрес за слушане |
| `CONTACT_DATA_DIR` | `site/data` | Папка за `contact-requests.jsonl` |
| `CONTACT_WEBHOOK_URL` | — | URL за препращане на запитванията (Slack/CRM/поща) |
| `TRUST_PROXY` | — | `1`, ако е зад reverse proxy, за да ползва `X-Forwarded-For` за rate limit |

Формата има honeypot поле и ограничение 5 заявки на 10 минути на IP.

## Какво да смените преди публикуване

1. **Бранд и контакт.** Брандът е „Авела“, а имейлът `hello@avela.bg` е примерен.
   Сменете адреса в `index.html` и `js/main.js` (константата `CONTACT_EMAIL`). Търсене: `rg "Авела|avela\.bg" site/`.
2. **OG изображение.** `assets/og-image.png` е генериран с `tools/make_brand_assets.py`; ако смените
   бранда, прегенерирайте или заменете изображението.
3. **Реални контактни данни / оферта.** Текстът е написан така, че да не обещава конкретни цени или
   срокове, но прегледайте твърденията (напр. „до 1 работен ден“) преди да ги публикувате.

## Демо разговори и транскрипции

Всичко за разговорите е в `tools/dialogues.json`: име, бизнес, кратко описание, резултат, акценти,
гласове и реплики. `tools/generate_demo_audio.py`:

1. генерира всяка реплика с ElevenLabs (`eleven_v4_turbo`, `language_code: "bg"`) с гласовете на
   Ангел, Георги, Милена и Йоана от `demo/personas.json` и български гласове за обаждащите се;
2. подрежда репликите с естествени паузи, нормализира силата на звука и записва MP3 в `assets/audio/`;
3. записва `js/demo-data.js` с транскрипции и точни таймкодове за синхронизация с плейъра.

В транскрипциите числата се показват с цифри (`11:30`, `0897 512 334`, `130 евро`). Когато озвучената
реплика трябва да звучи с думи, към реда в `tools/dialogues.json` се добавя поле `spoken` — то се дава
на ElevenLabs, а в сайта остава `text` с цифрите. Ако `spoken` липсва, се озвучава `text`.

```powershell
# от корена на проекта; ключът се чете от ELEVENLABS_API_KEY или demo/.env.local
.\.venv\Scripts\python.exe site\tools\generate_demo_audio.py
.\.venv\Scripts\python.exe site\tools\generate_demo_audio.py --only angel-dental
.\.venv\Scripts\python.exe site\tools\generate_demo_audio.py --force
```

Изисква се `ffmpeg`/`ffprobe` в PATH. Кешът на отделните реплики е в `tools/.cache/` (игнориран от git).
Генерираните MP3 файлове и `js/demo-data.js` са commit-нати, така че сайтът не зависи от API ключ.

Ако сте променили само метаданните в `tools/dialogues.json` (име, описание, резултат, път до портрет и т.н.)
и не искате да презаписвате аудиото, обновете `js/demo-data.js` без TTS заявки:

```powershell
.\.venv\Scripts\python.exe site\tools\generate_demo_audio.py --data-only
```

## Портрети на персоните (Gemini)

Портретите са генерирани с Gemini чрез настройките на проекта `youtube-stories`:
`GEMINI_API_KEY` и `GEMINI_IMAGE_MODEL` се четат от `C:\Users\Acer\Projects\youtube-stories\.env`
(или от пътя в `YOUTUBE_STORIES_ENV`). Промптовете и арт посоката са в `tools/persona_portraits.json`.

```powershell
# 0. Само ако google-genai още не е инсталиран в .venv
.\.venv\Scripts\python.exe -m pip install "google-genai>=1.0.0"

# 1. Генерира сурови PNG файлове в site/tools/.cache/persona-raw/ (изисква валиден ключ)
.\.venv\Scripts\python.exe site\tools\generate_persona_images.py

# 2. Реже 4:5 портрети (960×1200 WebP) и квадратни аватари (256×256 WebP) в assets/images/personas/
.\.venv\Scripts\python.exe site\tools\process_persona_images.py
```

- `generate_persona_images.py` извиква `generate_content` като `flux_runner.py` в `youtube-stories`
  и при неподдържан модел минава към Interactions API. Поддържа `--only <id>` и `--force`.
- `process_persona_images.py` оразмерява и компресира изображенията. Квадратните кропове за аватари
  са зададени в `AVATAR_BOXES`; ако сменяте снимката на персона, коригирайте кропа там.
- Суровите Gemini изображения и `.cache/` НЕ се commit-ват; готовите WebP файлове в
  `assets/images/personas/` се commit-ват и сайтът работи без ключ.
- Ако смените име на файл, обновете `portrait`/`avatar` в `tools/dialogues.json` и пуснете
  `generate_demo_audio.py --data-only`, за да се обнови `js/demo-data.js`.

**Ако имате собствени записи:** заменете MP3 файловете в `assets/audio/` (същите имена) и обновете
таймкодовете/метаданните в `js/demo-data.js`. Ако записите са различни разговори, редактирайте
`tools/dialogues.json` и пуснете генератора (или напишете собствени `transcript` редове в `demo-data.js`).
Аудио файловете трябва да са MP3 и да се сервират с поддръжка на Range заявки (вграденият `server.mjs` го прави).

## Структура

```
site/
  index.html              страницата (цялото съдържание е на български)
  css/styles.css          дизайн, теми за четирите демо бизнеса, адаптивност
  js/demo-data.js         генерирани метаданни + транскрипции
  js/main.js              навигация, демо плейър, калкулатор, FAQ, контактна форма
  assets/audio/           четирите MP3 разговора
  assets/images/personas/ портрети 960×1200 и аватари 256×256 (WebP)
  assets/fonts/           self-hosted woff2 шрифтове
  assets/og-image.png     социално превю 1200×630
  server.mjs              статичен сървър + /api/contact
  server.test.mjs         тестове на сървъра (node --test)
  tools/dialogues.json    сценарии и метаданни за демотата
  tools/persona_portraits.json  промптове за портретите
  tools/generate_demo_audio.py
  tools/generate_persona_images.py
  tools/process_persona_images.py
  tools/make_brand_assets.py
```

## Достъпност и поведение

- Всички текстове и етикети са на български; страницата е с `lang="bg"`.
- Демо табовете са `role="tablist"` с клавиатурна навигация (стрелки, Home/End).
- Плейърът има достъпни бутони, range контрола за позиция и клик върху реплика за превъртане до нея.
- При `prefers-reduced-motion` анимациите са изключени.
- Контактната форма валидира на клиента и на сървъра; при неуспешна заявка отваря `mailto:` към `CONTACT_EMAIL`.
