/**
 * Cloudflare Worker: пословный разбор → предложение на целевом языке.
 *
 * Секрет:  GROQ_API_KEY
 * Переменные:
 *   ALLOWED_ORIGIN — разрешённые Origin через запятую
 *                    (https://syniava-arch.github.io,http://127.0.0.1:8765)
 *   GROQ_MODEL     — необязательно, по умолчанию openai/gpt-oss-120b
 *
 * POST /  { text, dst, tokens:[{token, lemma, pos, tag, gloss, alts?, unknown?, fixed?}] }
 * 200    { sentence, model }
 * Ошибки { error } с кодом 4xx/5xx.
 */

const DEFAULT_MODEL = "openai/gpt-oss-120b";
const MAX_TOKENS = 120;
const MAX_TEXT = 1500;

const LANG_NAMES = {
  ru: "русский",
  en: "английский",
  de: "немецкий",
  lt: "литовский",
  lv: "латышский",
  pl: "польский",
};

function cleanToken(t) {
  const gloss = Array.isArray(t?.gloss)
    ? t.gloss.map((x) => String(x ?? "").trim()).filter(Boolean).slice(0, 4)
    : [String(t?.gloss ?? "").trim()].filter(Boolean);
  const alts = Array.isArray(t?.alts)
    ? t.alts.slice(0, 4).map((a) => ({
        lemma: String(a?.lemma ?? "").slice(0, 60),
        pos: String(a?.pos ?? "").slice(0, 24),
        tag: String(a?.tag ?? "").slice(0, 140),
        gloss: Array.isArray(a?.gloss)
          ? a.gloss.map((x) => String(x ?? "").trim()).filter(Boolean).slice(0, 4)
          : [],
      })).filter((a) => a.lemma || a.gloss.length)
    : [];
  return {
    token: String(t?.token ?? "").slice(0, 60),
    lemma: String(t?.lemma ?? "").slice(0, 60),
    pos: String(t?.pos ?? "").slice(0, 24),
    tag: String(t?.tag ?? "").slice(0, 160),
    gloss,
    alts,
    fixed: t?.fixed === true,
    unknown: t?.unknown === true,
  };
}

function fixedSentence(text, tokens) {
  if (!tokens.length || !tokens.every((t) => t.fixed && t.gloss.length)) return "";
  let s = tokens.map((t) => t.gloss[0]).filter(Boolean).join(" ").trim();
  if (!s) return "";
  s = s.charAt(0).toUpperCase() + s.slice(1);
  const tail = (String(text).match(/[.!?…]+$/) || [""])[0];
  if (tail) s = s.replace(/[.!?…]+$/, "") + tail;
  else if (!/[.!?…]$/.test(s)) s += ".";
  return s;
}

function tokenLines(tokens) {
  return tokens.map((t, i) => {
    const base = `${i + 1}. ${t.token} — лемма: ${t.lemma || "?"}; `
      + `часть речи: ${t.pos || "?"}; грамматика: ${t.tag || "?"}; `
      + `значение: ${t.gloss.join("; ") || "?"}`;
    const unknown = t.unknown
      ? `\n   нет в словаре${/^\p{Lu}/u.test(t.token)
          ? ": неизвестное имя собственное (транслитерировать)"
          : ": не выдумывать значение"}`
      : "";
    const alts = t.alts.length
      ? "\n   другие варианты: " + t.alts.map((a) =>
          `${a.lemma || "?"} (${a.pos || "?"}${a.tag ? `; ${a.tag}` : ""}): ${a.gloss.join("; ") || "?"}`
        ).join(" | ")
      : "";
    return base + unknown + alts;
  }).join("\n");
}

function systemPrompt(lang) {
  return (
    `Ты — литературный переводчик с прусского языка на ${lang}. ` +
    "На входе пословный разбор одного предложения. Составь естественное, " +
    "грамматически правильное предложение так, как его написал бы носитель, " +
    "а не подстрочник.\n" +
    "Правила:\n" +
    "1. Используй значения из разбора; при многозначности и при наличии «другие варианты» " +
    "выбирай подходящее по смыслу и соседним словам. Основное значение обычно уже выбрано " +
    "по контексту; меняй его, только если оно явно противоречит смыслу.\n" +
    "2. Согласуй падежи, числа, род, лица и времена; ставь предлоги и порядок слов так, " +
    "как требует целевой язык. Не путай 1 л. ед. и мн. ч.: pūja «(я/ты/он) пьёт», " +
    "pūjamai/pūjimai «мы пьём»; asmai «(мы) есть/являемся», asma «(я) есть».\n" +
    "3. Токены с частью речи date, num, phrase (или пометкой fixed) уже содержат готовую " +
    "форму — используй её (например, «5 марта 2023 года», «в 1273 году», «750 лет»).\n" +
    "4. Имена и фамилии (name/surname) не переводи по значению: передавай транслитерацией " +
    "(Mānts → Мантс, Gērks → Геркс, Sōča → Соча). Никогда не переводи Mānts как «сокровище».\n" +
    "5. Если у токена нет словарного значения (unknown): имя собственное передавай " +
    "транслитерацией, а незнакомое слово оставляй без выдуманного значения.\n" +
    "6. Проверенные по корпусу канала значения (по-русски; для другого целевого языка " +
    "передай тот же смысл): mēri = «думать, полагать» (не «мерить»); pūja/pūtun = «пить» " +
    "(не «пир»); pūjamai/pūjimai = «мы пьём»; asmai = «(мы) есть/являемся» (не «восьмой»); " +
    "labban dēinan / bētan / naktin = «добрый день / добрый вечер / спокойной ночи»; " +
    "labban = «хорошо, ладно» (перед существительным — «хороший, добрый»); " +
    "kaīls = «здравствуйте, привет», kaīls ankstāinai = «доброе утро», " +
    "kaīls wisēimans = «привет всем»; ērdiw = «пока»; etwinūis = «извините»; " +
    "daddisks = «молочный»; prōdukts = «продукт»; kintuppiks = «видео, ролик»; " +
    "kefīrs = «кефир»; wārmiwins = «красное вино»; gaīlawins = «белое вино»; " +
    "kitawīdisks = «другой, иной»; deznimais = «чаще»; kērdasetreps = «период»; " +
    "kanappja = «конопля»; billets = «билет»; panorāma = «панорама, вид»; " +
    "Nōrwegija = «Норвегия»; Slōwenija = «Словения»; madlimai = «пожалуйста " +
    "(ответ на благодарность)»; per/pēr = предлог «за, для» (не «слишком»); " +
    "tebbei = «тебе» (не «вы»); pa + дат. п. = «под», pa + вин. п. = «после» " +
    "(pa legēndans = «по/согласно»); mīlan после pēr = «любовь»; " +
    "prawerru = «надо, нужно».\n" +
    "7. Не добавляй и не выбрасывай смысл, не объясняй, не пиши вводных слов.\n" +
    "8. Сохраняй границы одного предложения, не соединяй его с другими и не ставь " +
    "точку с запятой вместо точки.\n" +
    "9. Верни только готовое предложение, без кавычек и подписей."
  );
}

export default {
  async fetch(request, env) {
    const allowed = String(env.ALLOWED_ORIGIN || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

    const origin = request.headers.get("Origin") || "";
    const originOk = allowed.length === 0 || allowed.includes(origin);
    const allowOrigin = allowed.length === 0
      ? "*"
      : (allowed.includes(origin) ? origin : allowed[0]);

    const cors = {
      "Access-Control-Allow-Origin": allowOrigin,
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
      "Access-Control-Max-Age": "86400",
      "Vary": "Origin",
    };

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: cors });
    }
    if (request.method === "GET") {
      return json({ ok: true, service: "prussian-rewrite" }, 200, cors);
    }
    if (request.method !== "POST") {
      return json({ error: "method not allowed" }, 405, cors);
    }
    if (!originOk) {
      return json({ error: "origin not allowed" }, 403, cors);
    }
    if (!env.GROQ_API_KEY) {
      return json({ error: "GROQ_API_KEY is not configured" }, 500, cors);
    }

    let body;
    try {
      body = await request.json();
    } catch {
      return json({ error: "invalid json" }, 400, cors);
    }

    const text = String(body.text || "").trim().slice(0, MAX_TEXT);
    const dst = String(body.dst || "ru");
    const tokens = Array.isArray(body.tokens)
      ? body.tokens.slice(0, MAX_TOKENS).map(cleanToken)
      : [];

    if (!text || tokens.length === 0) {
      return json({ error: "text and tokens are required" }, 400, cors);
    }
    if (dst === "prs") {
      return json({ error: "reverse synthesis is not supported yet" }, 400, cors);
    }

    // Готовые фразы (приветствия из корпуса) не требуют вызова LLM.
    const fixed = fixedSentence(text, tokens);
    if (fixed) {
      return json({ sentence: fixed, model: "dictionary" }, 200, cors);
    }

    const lang = LANG_NAMES[dst] || dst;
    const lines = tokenLines(tokens);

    const messages = [
      { role: "system", content: systemPrompt(lang) },
      {
        role: "user",
        content: `Исходное предложение: ${text}\n\nРазбор в исходном порядке:\n${lines}`,
      },
    ];

    const model = env.GROQ_MODEL || DEFAULT_MODEL;
    const payload = {
      model,
      messages,
      temperature: 0.2,
      max_tokens: 700,
    };
    // GPT-OSS — reasoning-модель; для одной фразы хватает низкого усилия.
    if (/^openai\/gpt-oss/.test(model)) payload.reasoning_effort = "low";
    let upstream;
    try {
      upstream = await fetch("https://api.groq.com/openai/v1/chat/completions", {
        method: "POST",
        headers: {
          "Authorization": `Bearer ${env.GROQ_API_KEY}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
      });
    } catch (err) {
      return json({ error: `groq request failed: ${String(err)}` }, 502, cors);
    }

    const data = await upstream.json().catch(() => ({}));
    if (!upstream.ok) {
      const msg = data?.error?.message || `Groq HTTP ${upstream.status}`;
      return json({ error: msg }, 502, cors);
    }

    let sentence = data?.choices?.[0]?.message?.content?.trim() || "";
    sentence = sentence
      .replace(/^(Предложение|Перевод|Sentence)\s*:\s*/i, "")
      .replace(/^["'«»„“]+|["'«»„“]+$/g, "")
      .trim();

    if (!sentence) {
      return json({ error: "empty response" }, 502, cors);
    }

    return json({ sentence, model: data.model || model }, 200, cors);
  },
};

function json(obj, status, cors) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { ...cors, "Content-Type": "application/json; charset=utf-8" },
  });
}
