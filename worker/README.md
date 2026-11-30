# Cloudflare Worker: разбор → предложение

Маленький прокси между сайтом на GitHub Pages и Groq. Ключ Groq хранится
только в секрете Cloudflare и никогда не попадает в браузер.

## 1. Создать Worker

1. dash.cloudflare.com → **Workers & Pages** → **Create** → **Worker**.
2. На экране выбора выберите **Hello World!** (не «Upload your static file» —
   это для статических файлов, и не GitHub — он нужен для CI).
3. Имя: `prussian-rewrite` → **Deploy**.
4. **Edit code** → удалите шаблон и вставьте `worker/worker.js` → **Deploy**.

Адрес будет вида:

```
https://prussian-rewrite.<ваш-поддомен>.workers.dev
```

`workers.dev` — это общий домен Cloudflare; `<ваш-поддомен>` задаётся один раз
для аккаунта. Скопируйте точный адрес из панели после деплоя.

## 2. Секрет и переменные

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
curl -s https://prussian-rewrite.<поддомен>.workers.dev \
  -H 'Origin: https://syniava-arch.github.io' \
  -H 'Content-Type: application/json' \
  -d '{
    "text": "Mēniks saulīkan weddi",
    "dst": "ru",
    "tokens": [
      {"token":"Mēniks","lemma":"mēniks","pos":"noun","tag":"sg.nom","gloss":["месяц","луна"]},
      {"token":"saulīkan","lemma":"saulīka","pos":"noun","tag":"sg.acc / pl.gen","gloss":["солнышко"]},
      {"token":"weddi","lemma":"westun","pos":"verb","tag":"prt.sg3","gloss":["вести","женить"]}
    ]
  }'
```

Ожидаемый ответ (модель может выбрать «месяц» или «луна»):

```json
{"sentence":"Луна солнышко вела.","model":"openai/gpt-oss-120b"}
```

Примечание: в словаре «месяц» — это `mēniks`; фольклорное написание
`mīniks` добавлено как алиас в `data/aliases.jsonl` и ведёт к статье
`mēniks-2` («месяц, луна»). Написание без макрона `miniks` остаётся
отдельным словом «кожевник».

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

В панели: **Edit code** → вставить новую версию → **Deploy**. Или через
`wrangler` (если установлен):

```bash
npx wrangler deploy worker/worker.js --name prussian-rewrite
```
