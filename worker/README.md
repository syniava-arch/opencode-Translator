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
| `GROQ_MODEL` | Text (необязательно) | `llama-3.3-70b-versatile` |

После добавления секрета нажмите **Deploy**, чтобы переменные применились.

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
    "text": "Mīniks saulīkan weddi",
    "dst": "ru",
    "tokens": [
      {"token":"Mīniks","lemma":"mīniks","pos":"noun","tag":"sg.nom","gloss":["месяц"]},
      {"token":"saulīkan","lemma":"saulīka","pos":"noun","tag":"sg.acc","gloss":["солнышко"]},
      {"token":"weddi","lemma":"westun","pos":"verb","tag":"prt.sg3","gloss":["вести","женить"]}
    ]
  }'
```

Ожидаемый ответ:

```json
{"sentence":"Месяц женился на солнышке.","model":"..."}
```

## 4. Ограничения

- Worker принимает только `POST` (и `GET` для проверки), максимум 120 токенов
  разбора и 1500 символов текста.
- Обратный синтез на прусский (`dst: "prs"`) пока запрещён: формы должен
  выбирать словарь, а не языковая модель.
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
