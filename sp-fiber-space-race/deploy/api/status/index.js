// SWA authenticates the private team route. Check the injected role again here.
module.exports = async function (context, req) {
  const headers = {"Content-Type":"application/json","Cache-Control":"private, no-store"};
  const fail = status => { context.res = {status, headers, body:"{}"} };
  try {
    const encoded = req.headers["x-ms-client-principal"];
    if (!encoded) return fail(403);
    const user = JSON.parse(Buffer.from(encoded, "base64").toString("utf8"));
    if (user.identityProvider !== "github" || !user.userRoles?.includes("planner")) return fail(403);
    const src = new URL(process.env.LIVE_READ_URL);
    if (src.protocol !== "https:" || !src.hostname.endsWith(".blob.core.windows.net")) return fail(503);
    const r = await fetch(src, {redirect:"error",signal:AbortSignal.timeout(5000)});
    if (!r.ok) return fail(503);
    const snapshot = await r.json();
    if (snapshot.company?.id !== process.env.LIVE_COMPANY || !process.env.LIVE_COMPANY) return fail(503);
    context.res = {status:200,headers,body:JSON.stringify(snapshot)};
  } catch { fail(503) }
};
