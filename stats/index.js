// One row per user per day: random id, version, language. No IP address, no headers, nothing else is stored.
export default {
  async fetch(request, env) {
    if (request.method !== "POST" || new URL(request.url).pathname !== "/ping") return new Response("Not found", { status: 404 });
    const { success } = await env.LIMIT.limit({ key: request.headers.get("cf-connecting-ip") ?? "none" });
    if (!success) return new Response(null, { status: 429 });
    const text = await request.text();
    let row;
    try { row = text.length < 300 ? JSON.parse(text) : null; } catch { row = null; }
    const ok = row && /^[0-9a-f]{32}$/.test(row.id) && /^[0-9.]{1,16}$/.test(row.version) && ["english", "turkish"].includes(row.language);
    if (!ok) return new Response(null, { status: 400 });
    await env.DB.prepare("INSERT INTO pings (day, id, version, language) VALUES (date('now'), ?, ?, ?) ON CONFLICT DO NOTHING")
      .bind(row.id, row.version, row.language).run();
    return new Response(null, { status: 204 });
  },
};
