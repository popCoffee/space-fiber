"""Adapt the team's offline-capable page for a signed-in, live-only deployment."""
from pathlib import Path
s = Path('deploy/live-template.html').read_text()
start = s.index('<script type="application/json" id="sample">')
s = s[:start] + s[s.index('</script>', start)+9:]
s = s.replace('const SOURCE = "data/status.json", POLL_MS = 3000', 'const SOURCE = "/api/status", POLL_MS = 10000')
assert 'const SOURCE = "/api/status"' in s
s = s[:s.index('function sample(why)')] + """
async function poll(){
  if (document.hidden) return;
  const b=$("banner");
  try {
    const r=await fetch(SOURCE,{cache:"no-store",redirect:"error"});
    if(!r.ok) throw Error();
    const d=await r.json();
    if(!d.company?.id || !d.updated_at) throw Error();
    render(d);
    $("src").textContent="Private team feed · "+d.company.id+" · refreshes every 10 seconds";
    b.hidden=true;
  } catch {
    b.hidden=false;
    b.textContent=data?"Refresh unavailable. Showing the last saved snapshot.":"Waiting for the private feed. Reload to refresh your sign-in.";
  }
}
document.addEventListener("visibilitychange",poll);
poll(); setInterval(poll,POLL_MS); setInterval(clock,1000);
""" + s[s.rindex('</script>'):]
Path('dist/live.html').write_text(s)
