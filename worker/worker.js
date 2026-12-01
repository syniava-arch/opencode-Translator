/**
 * Cloudflare Worker: пословный разбор → предложение на целевом языке.
 *
 * Секрет:  GROQ_API_KEY
 * Переменные:
 *   ALLOWED_ORIGIN — разрешённые Origin через запятую
 *                    (https://syniava-arch.github.io,http://127.0.0.1:8765)
 *   GROQ_MODEL     — необязательно, по умолчанию openai/gpt-oss-120b
 *
 * POST /  { text, dst, tokens:[{token, lemma, pos, tag, gloss}] }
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
    const tokens = Array.isArray(body.tokens) ? body.tokens.slice(0, MAX_TOKENS) : [];

    if (!text || tokens.length === 0) {
      return json({ error: "text and tokens are required" }, 400, cors);
    }
    if (dst === "prs") {
      return json({ error: "reverse synthesis is not supported yet" }, 400, cors);
    }

    const lang = LANG_NAMES[dst] || dst;
    const lines = tokens.map((t, i) => {
      const gloss = Array.isArray(t.gloss) ? t.gloss.join("; ") : String(t.gloss || "");
      return `${i + 1}. ${String(t.token || "").slice(0, 60)} — лемма: ${t.lemma || "?"}; `
        + `часть речи: ${t.pos || "?"}; грамматика: ${t.tag || "?"}; `
        + `значение: ${gloss || "?"}`;
    }).join("\n");

    const messages = [
      {
        role: "system",
        content:
          `Ты — литературный переводчик с прусского языка на ${lang}. ` +
          "На входе пословный разбор одного предложения. Составь естественное, " +
          "грамматически правильное предложение так, как его написал бы носитель, " +
          "а не подстрочник.\n" +
          "Правила:\n" +
          "1. Используй только значения из разбора; при многозначности выбирай " +
          "подходящее по смыслу и соседним словам.\n" +
          "2. Согласуй падежи, числа, род, лица и времена; ставь предлоги и порядок " +
          "слов так, как требует целевой язык.\n" +
          "3. Токены с частью речи date или num уже содержат готовую форму — " +
          "используй её (например, «5 марта 2023 года», «в 1273 году», «750 лет»).\n" +
          "4. Имена и фамилии (часть речи name/surname) не переводи: передавай " +
          "транслитерацией и не заменяй значениями похожих слов (Mānts — имя, " +
          "не «сокровище»).\n" +
          "5. Не добавляй и не выбрасывай смысл, не объясняй, не пиши вводных слов.\n" +
          "6. Сохраняй границы одного предложения, не соединяй его с другими и не " +
          "ставь точку с запятой вместо точки.\n" +
          "7. Верни только готовое предложение, без кавычек и подписей.",
      },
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
