"""Relay the display fields from the local viewer to one private Azure blob."""
import datetime as dt
import json
import os
import re
import time
import urllib.request as http
from urllib.parse import urlsplit


class LocalOnly(http.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


client = http.build_opener(http.ProxyHandler({}), LocalOnly())
secret = re.compile(r'(?i)(?:bearer\s+|(?:sr-|sk-|ghp_|github_pat_)[a-z0-9_-]{8}|https?://|[\w.-]+@[\w.-]+\.|[a-z0-9_+=/-]{48,}|["\x27]?(?:password|token|api[_-]?key|sig)["\x27]?\s*[:=])')


def field(value):
    if isinstance(value, str):
        return '[private]' if secret.search(value) else value[:240]
    return value if isinstance(value, (float, int)) else None


def select(obj, names):
    return {k: field(obj[k]) for k in names.split() if k in obj}


def snapshot(raw, company):
    if not company or raw['company']['id'] != company or raw['mode'] != 'live':
        raise ValueError('Wrong feed')
    out = select(raw, 'schema mode tick updated_at leaderboard_total')
    out['company'] = select(raw['company'], 'id name home_spaceport')
    out['controller'] = select(raw['controller'], 'state gaps stream_epoch last_seq')
    out['finance'] = select(raw['finance'], 'cash_usd debt_usd net_value_usd cash_floor_usd credit_limit_usd')
    out['finance']['history'] = [select(r, 'tick cash_usd debt_usd net_value_usd') for r in raw['finance']['history'][-400:]]
    out['leaderboard'] = [select(r, 'rank name net_value_usd is_us') for r in raw['leaderboard'][:12]]
    out['vehicles'] = [select(r, 'id name kind status location detail progress') for r in raw['vehicles'][:100]]
    out['market'] = []
    for r in raw['market'][:50]:
        row = select(r, 'commodity unit price_usd change_pct change_basis')
        row['history'] = [v for v in r.get('history', [])[-60:] if isinstance(v,(int,float))]
        out['market'].append(row)
    out['decisions'] = []
    for r in raw['decisions'][-40:]:
        row = select(r, 'tick title reason confidence')
        row['action_ids'] = [None] * min(100,len(r.get('action_ids') or []))
        out['decisions'].append(row)
    out['actions'] = []
    for r in raw['actions'][-100:]:
        row = select(r, 'tick_sent type summary cost_usd status')
        if isinstance(r.get('receipt'), dict):
            row['receipt'] = select(r['receipt'], 'tick ok')
            row['receipt']['summary'] = 'Confirmed' if r['receipt'].get('ok') else 'Unsuccessful'
        out['actions'].append(row)
    usage = raw.get('durable')
    if isinstance(usage, dict):
        out['durable'] = select(usage, 'calls errors error_rate_pct p50_ms p95_ms last_call_at recon_at recon_tick rank rank_of '
                                       'gap_to_next_usd lead_over_prev_usd leader_net_value_usd rfps_open_count our_listings our_contracts')
        out['durable']['tools'] = [select(r, 'name calls') for r in (usage.get('tools') or [])[:6] if isinstance(r, dict)]
        out['durable']['rfps'] = [select(r, 'title reward_usd deadline_tick') for r in (usage.get('rfps') or [])[:12] if isinstance(r, dict)]
        out['durable']['listings'] = [select(r, 'kind offers min_price_usd') for r in (usage.get('listings') or [])[:10] if isinstance(r, dict)]
    # Never relay private messages or raw packet bodies.
    out['events'] = [{'tick': field(e.get('tick')), 'kind': e['kind'], 'summary': e['kind'].replace('_',' ').capitalize()}
                     for e in raw['events'][-60:] if e.get('kind') in
                     ('action_receipt','command_queued','order_fill','flight_playback','assay_discovery','recon_geoscan','event')]
    return out


def read_local(company):
    with client.open('http://127.0.0.1:8787/data/status.json',timeout=5) as response:
        data = snapshot(json.load(response), company)
    return json.dumps(data, allow_nan=False, separators=(',', ':')).encode()


if __name__ == '__main__':
    url = os.environ['LIVE_WRITE_URL']
    dest = urlsplit(url)
    if dest.scheme != 'https' or not dest.hostname.endswith('.blob.core.windows.net') or dest.path != '/feed/current.json':
        raise SystemExit('Invalid destination')
    cutoff = dt.datetime.fromisoformat(os.environ['LIVE_UNTIL']).timestamp()
    while time.time() < cutoff:
        try:
            data = read_local(os.environ['LIVE_COMPANY'])
            req = http.Request(url, data, {'x-ms-blob-type':'BlockBlob','Content-Type':'application/json','Cache-Control':'no-store'},method='PUT')
            with client.open(req,timeout=6) as r:
                print('Published',r.status,flush=True)
        except Exception as error:
            print('Refresh failed',type(error).__name__,getattr(error,'code',''),flush=True)
        time.sleep(10)
