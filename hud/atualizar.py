#!/usr/bin/env python3
"""Atualiza hud.json (branch hud-data) com elo, PDL, vitórias/derrotas e o corte do Challenger no BR.
Roda no GitHub Actions. Fonte: OP.GG (servidor MCP público e leaderboard)."""
import json, os, re, sys, time, subprocess, urllib.request, html as H
from datetime import datetime, timezone, timedelta

NOME, TAG = os.environ.get('RIOT_NOME', 'PRIME INEFAVEL'), os.environ.get('RIOT_TAG', 'AURA')
DATA = sys.argv[1] if len(sys.argv) > 1 else 'data'
DURACAO = int(os.environ.get('DURACAO_MIN', '55')) * 60
INTERVALO = int(os.environ.get('INTERVALO_SEG', '120'))
BRT = timezone(timedelta(hours=-3))
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
MCP = 'https://mcp-api.op.gg/mcp'
DEBUG = {}

def http(url, data=None, headers=None, timeout=30):
    h = {'User-Agent': UA}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method='POST' if data is not None else 'GET')
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, dict(r.headers), r.read().decode('utf-8', 'replace')

# ---------- OP.GG MCP ----------
class Mcp:
    def __init__(self):
        self.sid = None; self.n = 0
    def call(self, method, params, notify=False):
        body = {'jsonrpc': '2.0', 'method': method, 'params': params}
        if not notify:
            self.n += 1; body['id'] = self.n
        h = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}
        if self.sid: h['Mcp-Session-Id'] = self.sid
        st, hd, txt = http(MCP, json.dumps(body).encode(), h)
        for k, v in hd.items():
            if k.lower() == 'mcp-session-id': self.sid = v
        if notify: return None
        # resposta pode vir como SSE
        if 'data:' in txt and not txt.lstrip().startswith('{'):
            msgs = [json.loads(l[5:].strip()) for l in txt.splitlines() if l.startswith('data:') and l[5:].strip()]
            msgs = [m for m in msgs if m.get('id') == self.n] or msgs
            return msgs[-1]
        return json.loads(txt)

_schema = None
def opgg_perfil():
    global _schema, _tool_renov
    m = Mcp()
    m.call('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {}, 'clientInfo': {'name': 'hud-inefavel', 'version': '1'}})
    m.call('notifications/initialized', {}, notify=True)
    if _schema is None:
        tl = m.call('tools/list', {})
        tools = {t['name']: t for t in tl.get('result', {}).get('tools', [])}
        _schema = tools.get('lol_get_summoner_profile', {}).get('inputSchema', {})
        DEBUG['schema_perfil'] = _schema
        DEBUG['ferramentas'] = sorted(tools)
        DEBUG['schema_partidas'] = tools.get('lol_list_summoner_matches', {}).get('inputSchema', {})
        _tool_renov = next((n for n in tools if n.startswith('lol') and 'renew' in n), None)
    if renovar(m):
        time.sleep(4)
    args = {}
    props = _schema.get('properties', {})
    for k, p in props.items():
        kl = k.lower()
        enum = p.get('enum') or (p.get('items') or {}).get('enum')
        if 'game_name' in kl or kl in ('name', 'summoner_name', 'riot_id_game_name', 'gamename'):
            args[k] = NOME
        elif 'tag' in kl:
            args[k] = TAG
        elif 'region' in kl:
            v = 'BR'
            if enum:
                v = next((e for e in enum if str(e).lower() in ('br', 'br1')), v)
            args[k] = v
        elif 'lang' in kl or 'locale' in kl:
            args[k] = next((e for e in (enum or []) if 'pt' in str(e).lower()), 'en_US')
        elif 'desired_output_fields' in kl:
            args[k] = ['data.summoner.{game_name,tagline,updated_at,renewable_at,revision_at}',
                       'data.summoner.league_stats[].{game_type,win,lose,updated_at}',
                       'data.summoner.league_stats[].tier_info.{tier,division,lp}',
                       'data.summoner.ladder_rank.{rank,total}']
    DEBUG['args_perfil'] = args
    r = m.call('tools/call', {'name': 'lol_get_summoner_profile', 'arguments': args})
    txt = ''.join(c.get('text', '') for c in r.get('result', {}).get('content', []))
    DEBUG['resposta_perfil'] = txt[:6000] if txt else json.dumps(r)[:3000]
    return ler_perfil(txt)

def ler_perfil(txt):
    """Aceita JSON ou texto; procura a fila solo/duo."""
    try:
        d = json.loads(txt)
    except Exception:
        d = None
    out = {}
    if d is not None:
        s = d.get('data', d)
        s = s.get('summoner', s) if isinstance(s, dict) else s
        stats = s.get('league_stats', []) if isinstance(s, dict) else []
        solo = next((x for x in stats if 'SOLO' in str(x.get('game_type', '')).upper()), None)
        if solo:
            ti = solo.get('tier_info') or {}
            out = {'tier': ti.get('tier'), 'division': ti.get('division'), 'lp': ti.get('lp'),
                   'wins': solo.get('win'), 'losses': solo.get('lose')}
        lr = s.get('ladder_rank') if isinstance(s, dict) else None
        if isinstance(lr, dict): out['ladderRank'] = lr.get('rank')
        elif isinstance(lr, (int, float)): out['ladderRank'] = lr
    else:
        # formato compacto do OP.GG MCP: LeagueStat("SOLORANKED",TierInfo("GRANDMASTER",1,1820),971,878,"2026-...")
        m = re.search(r'LeagueStat\("SOLORANKED",TierInfo\("?([A-Z]+|null)"?,(\w+),(\w+)\),(\w+),(\w+)(?:,"([^"]*)")?', txt)
        if m:
            out = {'tier': None if m.group(1) == 'null' else m.group(1), 'division': m.group(2), 'lp': m.group(3),
                   'wins': m.group(4), 'losses': m.group(5), 'opggUpdated': m.group(6)}
        hdr = re.search(r'class Summoner: ([\w,]+)', txt)
        vals = re.search(r'Summoner\(((?:"[^"]*"|null|-?\d+)(?:,(?:"[^"]*"|null|-?\d+))*)', txt)
        if hdr and vals:
            vv = re.findall(r'"([^"]*)"|(null)|(-?\d+)', vals.group(1))
            vv = [x[0] or x[2] or None for x in vv]
            for nome, v in zip(hdr.group(1).split(','), vv):
                if nome in ('updated_at', 'renewable_at', 'revision_at'):
                    out[{'updated_at': 'opggUpdated', 'renewable_at': 'renewableAt', 'revision_at': 'revisionAt'}[nome]] = v
        lr = re.search(r'LadderRank\((\d+),', txt)
        if lr: out['ladderRank'] = lr.group(1)
    for k in ('lp', 'wins', 'losses', 'ladderRank'):
        if out.get(k) is not None:
            try: out[k] = int(out[k])
            except Exception: out[k] = None
    if out.get('tier'): out['tier'] = str(out['tier']).upper()
    return out if out.get('lp') is not None and out.get('wins') is not None else None

# ---------- pedir pro OP.GG atualizar o perfil pela API da Riot (ferramenta oficial de renovação do MCP) ----------
RENOVAR_MIN = int(os.environ.get('RENOVAR_MIN', '4'))
_ult_renov = 0
_tool_renov = None
def renovar(m):
    global _ult_renov
    if not _tool_renov or time.time() - _ult_renov < RENOVAR_MIN * 60: return False
    _ult_renov = time.time()
    try:
        r = m.call('tools/call', {'name': _tool_renov, 'arguments': {'game_name': NOME, 'tag_line': TAG, 'region': 'BR'}})
        txt = ''.join(c.get('text', '') for c in r.get('result', {}).get('content', [])) or json.dumps(r)
        DEBUG['renovacao'] = time.strftime('%H:%M:%S ') + txt[:400]
        return True
    except Exception as e:
        DEBUG['renovacao'] = 'erro ' + repr(e)[:300]
        return False

# ---------- u.gg: pede atualização do perfil (igual ao botão Update do site) e lê a ranqueada ----------
UGG = 'https://u.gg/api'
_ugg_season = None
_ugg_ult_update = 0
def ugg(query, variables):
    h = {'Content-Type': 'application/json', 'Accept': 'application/json', 'Origin': 'https://u.gg', 'Referer': 'https://u.gg/'}
    st, hd, txt = http(UGG, json.dumps({'query': query, 'variables': variables}).encode(), h)
    return json.loads(txt)

Q_UPDATE = '''mutation UpdatePlayerProfile($regionId: String!, $riotUserName: String!, $riotTagLine: String!) {
  updatePlayerProfile(regionId: $regionId, riotUserName: $riotUserName, riotTagLine: $riotTagLine) { success errorReason }
}'''
Q_RANKS = '''query getProfileRanks($regionId: String!, $seasonId: Int!, $riotUserName: String!, $riotTagLine: String!) {
  fetchProfileRanks(riotUserName: $riotUserName, riotTagLine: $riotTagLine, regionId: $regionId, seasonId: $seasonId) {
    rankScores { lastUpdatedAt losses lp queueType rank role seasonId tier wins }
  }
}'''
def ugg_perfil():
    global _ugg_season, _ugg_ult_update
    v = {'regionId': 'br1', 'riotUserName': NOME, 'riotTagLine': TAG}
    if time.time() - _ugg_ult_update > int(os.environ.get('UGG_UPDATE_SEG', '170')):
        _ugg_ult_update = time.time()
        try:
            r = ugg(Q_UPDATE, v); DEBUG['ugg_update'] = json.dumps(r)[:300]
            time.sleep(6)
        except Exception as e:
            DEBUG['ugg_update'] = 'erro ' + repr(e)[:300]
    seasons = [_ugg_season] if _ugg_season else list(range(32, 20, -1))
    for sid in seasons:
        r = ugg(Q_RANKS, dict(v, seasonId=sid))
        rs = (((r.get('data') or {}).get('fetchProfileRanks') or {}).get('rankScores')) or []
        solo = next((x for x in rs if 'solo' in str(x.get('queueType', '')).lower()), None)
        if solo and solo.get('wins'):
            if not _ugg_season: DEBUG['ugg_season'] = sid
            _ugg_season = sid
            DEBUG['ugg_solo'] = solo
            return {'tier': str(solo.get('tier') or '').upper() or None, 'lp': int(solo['lp']),
                    'wins': int(solo['wins']), 'losses': int(solo['losses'])}
        if not _ugg_season and sid == seasons[0]: DEBUG['ugg_resp_exemplo'] = json.dumps(r)[:600]
    return None

# ---------- OP.GG: pedir atualização do perfil (botão Atualizar do site) ----------
_opgg_ult = 0
_opgg_url = None
PAG_OPGG = 'https://op.gg/lol/summoners/br/%s-%s' % (urllib.request.quote(NOME), TAG)
_acoes = {}
_puuid = None
def opgg_descobrir():
    """Acha no código do site do OP.GG a ação que o botão Atualizar chama (muda a cada versão do site)."""
    st, hd, page = http(PAG_OPGG, headers={'Accept': 'text/html'})
    srcs = list(dict.fromkeys(re.findall(r'<script[^>]+src="([^"]+)"', page)))
    acoes = {}
    for c in srcs:
        if c.startswith('/'): c = 'https://op.gg' + c
        try:
            _, _, js = http(c, timeout=15)
        except Exception:
            continue
        for m in re.finditer(r'createServerReference\)\("([0-9a-f]{30,})",[^;]{0,120}?"(renewal|renewalStatus)"\)', js):
            acoes[m.group(2)] = m.group(1)
        if 'renewal' in acoes and 'renewalStatus' in acoes: break
    DEBUG['opgg_acoes'] = acoes
    return acoes

def acao(nome, args):
    h = {'Accept': 'text/x-component', 'Content-Type': 'text/plain;charset=UTF-8', 'Next-Action': _acoes[nome],
         'Origin': 'https://op.gg', 'Referer': PAG_OPGG}
    st, hd, txt = http(PAG_OPGG, data=json.dumps(args).encode(), headers=h, timeout=25)
    return st, txt

def opgg_renovar():
    global _opgg_ult, _acoes, _puuid
    if time.time() - _opgg_ult < int(os.environ.get('OPGG_RENOVAR_SEG', '150')): return False
    _opgg_ult = time.time()
    try:
        if not _acoes.get('renewal'): _acoes = opgg_descobrir()
        if not _puuid:
            m = Mcp()
            m.call('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {}, 'clientInfo': {'name': 'hud-inefavel', 'version': '1'}})
            m.call('notifications/initialized', {}, notify=True)
            r = m.call('tools/call', {'name': 'lol_get_summoner_profile', 'arguments': {'game_name': NOME, 'tag_line': TAG, 'region': 'BR', 'desired_output_fields': ['data.summoner.{puuid}']}})
            t = ''.join(c.get('text', '') for c in r.get('result', {}).get('content', []))
            mm = re.search(r'Summoner\("([^"]+)"', t); _puuid = mm.group(1) if mm else None
        if not (_acoes.get('renewal') and _puuid): return False
        st, txt = acao('renewal', [{'region': 'br', 'puuid': _puuid}])
        log = ['renewal %s %s' % (st, txt[-250:])]
        for _ in range(6):
            if not _acoes.get('renewalStatus') or re.search(r'FINISH|SUCCESS|ALREADY|RENEWAL_FAILED|TOO_MANY', txt): break
            time.sleep(3)
            st, txt = acao('renewalStatus', [{'region': 'br', 'puuid': _puuid}])
            log.append('status %s %s' % (st, txt[-200:]))
        DEBUG['opgg_renovar'] = log
        if st == 404 or 'not found' in txt.lower(): _acoes = {}
        return True
    except Exception as e:
        DEBUG['opgg_renovar'] = 'erro ' + repr(e)[:300]
        _acoes = {}
        return False

# ---------- leaderboard do OP.GG (lista do Master+ que o OP.GG puxa da Riot) ----------
_lb_pag = None
def linha_leaderboard(page_html):
    i = page_html.find('<tr id="%s-%s"' % (NOME, TAG))
    if i < 0: return None
    row = page_html[i:page_html.find('</tr>', i)]
    rk = re.search(r'<td[^>]*>(\d+)</td>', row)
    tier = re.search(r'md:block">([A-Za-z]+)</div>', row)
    lp = re.search(r'<div class="text-gray-600">([\d,.]+)</div>', row)
    w = re.search(r'>(\d+)<!-- -->W<', row)
    l = re.search(r'>(\d+)<!-- -->L<', row)
    if not (lp and w and l): return None
    n = lambda x: int(re.sub(r'\D', '', x))
    return {'tier': tier.group(1).upper() if tier else None, 'lp': n(lp.group(1)), 'wins': int(w.group(1)),
            'losses': int(l.group(1)), 'ladderRank': int(rk.group(1)) if rk else None}

def leaderboard(rank):
    global _lb_pag
    pg = _lb_pag or max(1, (int(rank or 326) - 1) // 100 + 1)
    for p in [pg, pg + 1, pg - 1, pg + 2, pg - 2]:
        if p < 1: continue
        st, hd, page = http('https://op.gg/lol/leaderboards/tier?region=br&page=%d' % p, headers={'Accept': 'text/html', 'Accept-Language': 'en-US'})
        r = linha_leaderboard(page)
        if r:
            _lb_pag = p
            return r
    return None

# ---------- corte do Challenger (leaderboard do OP.GG) ----------
def texto_rsc(page):
    """Junta o HTML e os pedaços do Next.js (self.__next_f.push) num texto só."""
    partes = [page]
    for m in re.finditer(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', page):
        try: partes.append(json.loads('"' + m.group(1) + '"'))
        except Exception: pass
    return '\n'.join(partes)

def linhas_leaderboard(page):
    t = texto_rsc(page)
    rows = {}
    for m in re.finditer(r'\{[^{}]{0,1500}\}', t):
        blk = m.group(0)
        rk = re.search(r'"(?:ladder_)?rank"\s*:\s*(\d+)', blk)
        lp = re.search(r'"lp"\s*:\s*(\d+)', blk)
        if rk and lp:
            rows[int(rk.group(1))] = int(lp.group(1))
    return rows, t

def corte_challenger(vagas=200):
    url = 'https://op.gg/lol/leaderboards/tier?region=br&page=%d' % ((vagas - 1) // 100 + 1)
    st, hd, page = http(url, headers={'Accept': 'text/html', 'Accept-Language': 'pt-BR,pt;q=0.9'})
    rows, t = linhas_leaderboard(page)
    DEBUG['leaderboard_linhas'] = len(rows)
    if not rows:
        i = t.find('"lp"')
        DEBUG['leaderboard_amostra'] = t[max(0, i-1500):i+1500] if i >= 0 else H.unescape(page[:3000])
        return None
    if vagas in rows: return rows[vagas]
    return min(rows.values())

# ---------- estado ----------
def agora(): return datetime.now(timezone.utc)

def carregar():
    try:
        with open(os.path.join(DATA, 'hud.json')) as f: return json.load(f)
    except Exception: return {}

def lp_por_vitoria(hist):
    deltas = []
    for a, b in zip(hist, hist[1:]):
        if b['wins'] == a['wins'] + 1 and b['losses'] == a['losses'] and b.get('tier') == a.get('tier'):
            dl = b['lp'] - a['lp']
            if 5 <= dl <= 45: deltas.append(dl)
    deltas = deltas[-12:]
    return round(sum(deltas) / len(deltas), 1) if deltas else None

def salvar(st, msg):
    with open(os.path.join(DATA, 'hud.json'), 'w') as f: json.dump(st, f, ensure_ascii=False, indent=1)
    with open(os.path.join(DATA, 'debug.json'), 'w') as f: json.dump(DEBUG, f, ensure_ascii=False, indent=1, default=str)
    g = lambda *a: subprocess.run(['git', '-C', DATA] + list(a), check=False, capture_output=True, text=True)
    g('add', 'hud.json', 'debug.json')
    if g('diff', '--cached', '--quiet').returncode == 0: return
    g('-c', 'user.name=hud-bot', '-c', 'user.email=hud-bot@users.noreply.github.com', 'commit', '-m', msg)
    for _ in range(3):
        if g('push', 'origin', 'HEAD:hud-data').returncode == 0: return
        g('pull', '--rebase', 'origin', 'hud-data'); time.sleep(3)

def rodada(st, pegar_corte):
    p = None
    if opgg_renovar(): time.sleep(3)
    try:
        p = opgg_perfil()
    except Exception as e: DEBUG['erro_perfil'] = repr(e)
    try:
        lb = leaderboard((p or {}).get('ladderRank') or st.get('ladderRank'))
        DEBUG['leaderboard'] = lb
    except Exception as e:
        lb = None; DEBUG['erro_leaderboard'] = repr(e)[:300]
    try:
        ug = ugg_perfil()
    except Exception as e:
        ug = None; DEBUG['erro_ugg'] = repr(e)[:300]
    # fica com a fonte que já contou mais partidas (a mais nova)
    fontes = [('perfil', p), ('leaderboard', lb), ('ugg', ug)]
    fontes = [(n, f) for n, f in fontes if f and f.get('wins') is not None and f.get('lp') is not None]
    if fontes:
        nome, melhor = max(fontes, key=lambda nf: nf[1]['wins'] + nf[1]['losses'])
        base = dict(p or lb or {})
        base.update({k: v for k, v in melhor.items() if v is not None})
        p = base
        DEBUG['fonte'] = nome
        DEBUG['jogos_por_fonte'] = {n: f['wins'] + f['losses'] for n, f in fontes}
    if os.environ.get('CORTE') == '1' and (pegar_corte or not st.get('cutoffLp')):
        try:
            c = corte_challenger()
            if c: st['cutoffLp'] = c; st['cutoffAt'] = agora().isoformat()
        except Exception as e: DEBUG['erro_corte'] = repr(e)
    if not p:
        print('sem perfil nesta rodada', DEBUG.get('erro_perfil', '')); return False
    hoje = agora().astimezone(BRT).strftime('%Y-%m-%d')
    snap = {'t': agora().isoformat(), 'tier': p['tier'], 'lp': p['lp'], 'wins': p['wins'], 'losses': p['losses']}
    mudou = (st.get('lp'), st.get('wins'), st.get('losses'), st.get('tier')) != (p['lp'], p['wins'], p['losses'], p['tier'])
    st.update(p)
    st['riotId'] = NOME + '#' + TAG
    if not st.get('start') or os.environ.get('RESET_RUSH') == '1':
        st['start'] = dict(snap, date=hoje)
    if (st.get('day') or {}).get('date') != hoje:
        st['day'] = dict(snap, date=hoje)
    hist = st.get('history', [])
    if mudou or not hist: hist.append(snap)
    st['history'] = hist[-60:]
    medido = lp_por_vitoria(st['history'])
    st['lpPerWin'] = medido or int(os.environ.get('PDL_POR_VITORIA', '29'))
    st['lpPerWinMedido'] = bool(medido)
    st['updated'] = agora().isoformat()
    st['source'] = 'op.gg'
    return mudou

def main():
    st = carregar()
    fim = time.time() + DURACAO
    ultimo_corte = 0; ultimo_save = 0; i = 0
    while True:
        i += 1
        pegar_corte = time.time() - ultimo_corte > 600
        mudou = rodada(st, pegar_corte)
        if pegar_corte: ultimo_corte = time.time()
        print(time.strftime('%H:%M:%S'), json.dumps({k: st.get(k) for k in ('tier', 'lp', 'wins', 'losses', 'ladderRank', 'cutoffLp', 'lpPerWin')}))
        if st.get('updated') and (mudou or time.time() - ultimo_save > 600 or i == 1):
            salvar(st, 'hud: %s %s PDL %sV %sD' % (st.get('tier'), st.get('lp'), st.get('wins'), st.get('losses')))
            ultimo_save = time.time()
        elif i == 1:
            salvar(st, 'hud: debug')
        if time.time() + INTERVALO > fim: break
        time.sleep(INTERVALO)

if __name__ == '__main__':
    main()
