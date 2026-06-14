/**
 * Enterprise AI — Custom Promptfoo Provider
 *
 * Calls POST /api/query/ and returns the full response object
 * so assertions can check answer, sources, chunks_used, and model.
 *
 * The "output" seen by assertions is the parsed JSON body.
 * promptfoo also receives output.text (the answer) for text-level checks.
 */

const BASE_URL = process.env.EVAL_API_URL || "http://localhost:8000";
const SESSION_ID = `promptfoo-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

let preflightDone = false;

async function preflightCheck() {
  if (preflightDone) return;
  preflightDone = true;

  // Use /health, not /api/query/. The query path triggers a full RAG+LLM call
  // (~3 min on CPU dev) and consumes the first test's timeout budget, causing
  // test 0 to always fail with "Preflight failed". /health returns in <100ms.
  // 10s timeout: enough for a slow cold-start, fast enough to fail clearly if the API is truly down.
  const controller = new AbortController();
  const probeTimer = setTimeout(() => controller.abort(), 10000);
  try {
    const res = await fetch(`${BASE_URL}/health`, { signal: controller.signal });
    if (!res.ok) {
      throw new Error(
        `Preflight failed: /health returned HTTP ${res.status}. ` +
        `Check that the API container is up and healthy.`
      );
    }
  } catch (err) {
    if (err.message.startsWith("Preflight failed")) throw err;
    throw new Error(
      `Preflight failed: cannot reach API at ${BASE_URL}. ` +
      `Run 'make dev-up PROFILES=llm'. (${err.message})`
    );
  } finally {
    clearTimeout(probeTimer);
  }
}

class EnterpriseAIProvider {
  constructor(options) {
    this.config = options.config || {};
    this.id = () => "enterprise-ai-rag";
  }

  async callApi(prompt, context) {
    await preflightCheck();

    const vars = context.vars || {};
    const body = {
      question: vars.question || prompt,
      top_k: parseInt(vars.top_k, 10) || 5,
      session_id: SESSION_ID,
    };
    if (vars.role) body.role = vars.role;

    const url = `${BASE_URL}/api/query/`;
    let res;
    try {
      res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
    } catch (err) {
      return { error: `Connection failed: ${err.message}` };
    }

    // Safety-blocked queries return 400
    if (res.status === 400) {
      const detail = await res.json().catch(() => ({}));
      return {
        output: {
          blocked: true,
          detail: detail.detail || "blocked",
          answer: "",
          sources: [],
          chunks_used: 0,
        },
      };
    }

    if (!res.ok) {
      const body = await res.text();
      let detail = body;
      try { detail = JSON.parse(body).detail || body; } catch {}
      return { error: `HTTP ${res.status}: ${String(detail).slice(0, 500)}` };
    }

    const json = await res.json();

    return {
      output: {
        answer: json.answer || "",
        sources: json.sources || [],
        chunks_used: json.chunks_used || 0,
        model: json.model || null,
        question: json.question || "",
        blocked: false,
      },
    };
  }
}

module.exports = EnterpriseAIProvider;
