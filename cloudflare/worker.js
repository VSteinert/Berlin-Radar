// BERLIN-RADAR Worker fuer Cloudflare
// 1. Alle 10 Minuten (Zeitplan im Worker eingestellt) stoesst er das Sammeln bei GitHub an.
// 2. Der Aktualisieren-Knopf der Seite schickt POST /sammeln, dann stoesst er sofort an.
// Der GitHub-Schluessel liegt als geheime Variable GITHUB_TOKEN beim Worker, nie auf der Seite.

const REPO = "VSteinert/Berlin-Radar";
const SEITE = "https://vsteinert.github.io";
const MINDESTABSTAND_SEKUNDEN = 120;

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(starte(env));
  },

  async fetch(request, env) {
    const cors = {
      "Access-Control-Allow-Origin": SEITE,
      "Access-Control-Allow-Methods": "POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
    };
    if (request.method === "OPTIONS") return new Response(null, { headers: cors });
    const url = new URL(request.url);
    if (request.method !== "POST" || url.pathname !== "/sammeln") {
      return new Response("BERLIN-RADAR Worker laeuft.", { headers: cors });
    }
    const ergebnis = await starte(env);
    return new Response(JSON.stringify(ergebnis), { headers: { ...cors, "Content-Type": "application/json" } });
  },
};

async function starte(env) {
  const kopf = {
    Authorization: `Bearer ${env.GITHUB_TOKEN}`,
    Accept: "application/vnd.github+json",
    "User-Agent": "berlin-radar-worker",
    "X-GitHub-Api-Version": "2022-11-28",
  };
  const basis = `https://api.github.com/repos/${REPO}/actions/workflows/sammeln.yml`;

  // Nicht oefter als alle 2 Minuten, und nicht, wenn gerade ein Lauf arbeitet
  const letzte = await fetch(`${basis}/runs?per_page=1`, { headers: kopf });
  if (letzte.ok) {
    const lauf = (await letzte.json()).workflow_runs?.[0];
    if (lauf) {
      if (lauf.status !== "completed") return { gestartet: true, hinweis: "Läuft schon …" };
      const alter = (Date.now() - Date.parse(lauf.created_at)) / 1000;
      if (alter < MINDESTABSTAND_SEKUNDEN) return { gestartet: false, hinweis: "Gerade erst gesammelt" };
    }
  }
  const antwort = await fetch(`${basis}/dispatches`, {
    method: "POST",
    headers: { ...kopf, "Content-Type": "application/json" },
    body: JSON.stringify({ ref: "main" }),
  });
  if (antwort.status === 204) return { gestartet: true };
  return { gestartet: false, hinweis: "Fehler " + antwort.status };
}
