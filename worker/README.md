# Cloudflare Worker: разбор → предложение

Маленький прокси между сайтом на GitHub Pages и Groq. Ключ Groq хранится
только в секрете Cloudflare и никогда не попадает в браузер.

## Быстрый деплой через Wrangler

`wrangler.toml` уже лежит рядом с `worker.js`. В нём зафиксированы имя
`translator`, точка входа, `compatibility_date` и переменные
`ALLOWED_ORIGIN`/`GROQ_MODEL`. Имя важно: живой адрес
`https://translator.prussian-rewrite.workers.dev` означает, что воркер
называется `translator`, а `prussian-rewrite` — поддомен аккаунта.

```bash
cd worker
npx wrangler@4 login --use-keyring   # один раз, откроет браузер
npx wrangler@4 whoami
npx wrangler@4 deploy
```

Секрет Groq хранится отдельно и не попадает в git:

```bash
npx wrangler@4 secret put GROQ_API_KEY
```

Если `GROQ_API_KEY` уже добавлен в Dashboard, повторять не нужно: деплой
кода секрет не удаляет. Переменные `ALLOWED_ORIGIN` и `GROQ_MODEL` заданы
в `wrangler.toml`.

Проверка:

```bash
curl -s https://translator.prussian-rewrite.workers.dev
# {"ok":true,"service":"prussian-rewrite"}
```

Логи в реальном времени: `npx wrangler@4 tail`.

Если `npx` падает с `EACCES` на `~/.npm/_cacache`, укажите отдельный кэш:

```bash
npm_config_cache="$HOME/.npm-wrangler" npx wrangler@4 deploy
```

## 1. Создать Worker вручную (если не используете Wrangler)

1. dash.cloudflare.com → **Workers & Pages** → **Create** → **Worker**.
2. На экране выбора выберите **Hello World!** (не «Upload your static file» —
   это для статических файлов, и не GitHub — он нужен для CI).
3. Имя: `translator` → **Deploy**.
4. **Edit code** → удалите шаблон и вставьте `worker/worker.js` → **Deploy**.

Адрес будет вида:

```
https://<имя-воркера>.<поддомен-аккаунта>.workers.dev
```

В текущем аккаунте это
`https://translator.prussian-rewrite.workers.dev`: имя воркера `translator`,
поддомен `prussian-rewrite`. Не путайте их: `--name prussian-rewrite` создаст
второй воркер, а не обновит текущий.

## 2. Секрет и переменные

При деплое через Wrangler `ALLOWED_ORIGIN` и `GROQ_MODEL` уже заданы в
`wrangler.toml`; дублировать их в Dashboard не нужно. Секрет `GROQ_API_KEY`
задаётся отдельно командой `npx wrangler@4 secret put GROQ_API_KEY` или
в панели:

**Settings → Variables and Secrets**:

| Имя | Тип | Значение |
|---|---|---|
| `GROQ_API_KEY` | Secret | ключ из console.groq.com |
| `ALLOWED_ORIGIN` | Text | `https://syniava-arch.github.io,http://127.0.0.1:8765,http://localhost:8765` |
| `GROQ_MODEL` | Text (необязательно) | `openai/gpt-oss-120b` |

После добавления секрета нажмите **Deploy**, чтобы переменные применились.

Если панель показывает «Update your Wrangler configuration with these changes
to keep deployments in sync» — это необязательная подсказка для проектов,
которые деплоятся через `wrangler.jsonc`. При деплое из панели её можно
игнорировать. Но проверьте пары «имя → значение»: в сниппете не должно быть
`GROQ_API_KEY` со списком Origin — там должен быть только ключ Groq, а список
Origin относится к `ALLOWED_ORIGIN`.

## 3. Проверка

Откройте адрес Worker в браузере — должен вернуться JSON:

```json
{"ok":true,"service":"prussian-rewrite"}
```

Проверка POST (Origin должен совпадать с `ALLOWED_ORIGIN`):

```bash
curl -s https://translator.prussian-rewrite.workers.dev \
  -H 'Origin: https://syniava-arch.github.io' \
  -H 'Content-Type: application/json' \
  -d '{
    "text": "Mes turrimai passan",
    "dst": "ru",
    "tokens": [
      {"token":"Mes","lemma":"mes","pos":"pron","tag":"","gloss":["мы"]},
      {"token":"turrimai","lemma":"turrimai","pos":"verb","tag":"","gloss":["иметь","должным быть"]},
      {"token":"passan","lemma":"pass","pos":"noun","tag":"мн. ч., родительный / ед. ч., винительный","gloss":["паспорт"]}
    ]
  }'
```

Ожидаемый ответ:

```json
{"sentence":"Мы должны иметь паспорт.","model":"openai/gpt-oss-120b"}
```

Примечание: в словаре «месяц» — это `mēniks`; фольклорное написание
`mīniks` добавлено как алиас в `data/aliases.jsonl` и ведёт к статье
`mēniks-2` («месяц, луна»). Написание без макрона `miniks` остаётся
отдельным словом «кожевник». Заглавный `Mēniks` может разбираться как имя
`Меникс`, поэтому для проверки Worker лучше брать однозначную фразу.

## 4. Ограничения

- Worker принимает только `POST` (и `GET` для проверки), максимум 120 токенов
  разбора и 1500 символов текста.
- Модель по умолчанию — `openai/gpt-oss-120b` (reasoning_effort `low`).
  `llama-3.3-70b-versatile` и `llama-3.1-8b-instant` в 2026 году переведены
  на Enterprise-тариф и обычному ключу недоступны: Groq отвечает
  `The model ... does not exist or you do not have access to it`.
- Если в `GROQ_MODEL` указана другая модель, параметр `reasoning_effort`
  не отправляется.
- Обратный синтез на прусский (`dst: "prs"`) пока запрещён: формы должен
  выбирать словарь, а не языковая модель.
- Имена и фамилии (`pos: "name"` / `"surname"`) не переводятся: модель
  передаёт их транслитерацией и не заменяет значениями похожих слов
  (`Mānts` — имя/фамилия, а не «сокровище»).
- `ALLOWED_ORIGIN` проверяется по заголовку `Origin`; это защита от случайных
  сайтов, но не полноценная авторизация. При злоупотреблении можно добавить
  Cloudflare Turnstile или лимит по IP.
- Бесплатный тариф Workers: 100 тыс. запросов в день; лимиты Groq зависят от
  модели и аккаунта.

## 5. Обновление кода

Основной способ — из каталога `worker/`:

```bash
cd worker
npx wrangler@4 deploy
```

`wrangler.toml` уже указывает на живой воркер `translator`, поэтому команда
обновляет именно `https://translator.prussian-rewrite.workers.dev`.

Резервный способ: в панели **Edit code** → вставить новую версию →
**Deploy**.
