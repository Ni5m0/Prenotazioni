#!/usr/bin/env python3
# Black-Out · ponte stampante comande
# Legge i nuovi ordini da Firebase e li stampa sulla stampante termica di rete (ESC/POS, porta 9100).
# Gira sul Raspberry del locale. Usa solo Python 3 standard: niente da installare.
import json, os, socket, sys, time, unicodedata, urllib.request, urllib.error
from datetime import datetime

CONF = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.json')
C = json.load(open(CONF))
API_KEY, PROJECT = C['apiKey'], C['projectId']
EMAIL, PASSWORD = C['email'], C['password']
PRN_IP, PRN_PORT = C.get('printer', '192.168.1.203'), int(C.get('port', 9100))
COPIE = int(C.get('copie', 1))
BASE = f'https://firestore.googleapis.com/v1/projects/{PROJECT}/databases/(default)/documents'

def log(*a):
    print(datetime.now().strftime('%d/%m %H:%M:%S'), *a, flush=True)

def http(url, data=None, method=None, token=None):
    h = {'Content-Type': 'application/json'}
    if token:
        h['Authorization'] = 'Bearer ' + token
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode() or '{}')

_tok = {'t': None, 'exp': 0, 'ref': None}
def token():
    if _tok['t'] and time.time() < _tok['exp'] - 120:
        return _tok['t']
    if _tok['ref']:
        try:
            r = http(f'https://securetoken.googleapis.com/v1/token?key={API_KEY}', {'grant_type': 'refresh_token', 'refresh_token': _tok['ref']})
            _tok.update(t=r['id_token'], ref=r['refresh_token'], exp=time.time() + int(r['expires_in']))
            return _tok['t']
        except Exception as e:
            log('refresh token fallito:', e)
    r = http(f'https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={API_KEY}', {'email': EMAIL, 'password': PASSWORD, 'returnSecureToken': True})
    _tok.update(t=r['idToken'], ref=r['refreshToken'], exp=time.time() + int(r['expiresIn']))
    log('accesso a Firebase ok')
    return _tok['t']

def val(v):
    """Converte un valore Firestore REST in Python."""
    if 'stringValue' in v: return v['stringValue']
    if 'integerValue' in v: return int(v['integerValue'])
    if 'doubleValue' in v: return float(v['doubleValue'])
    if 'booleanValue' in v: return v['booleanValue']
    if 'nullValue' in v: return None
    if 'timestampValue' in v: return v['timestampValue']
    if 'mapValue' in v: return {k: val(x) for k, x in v['mapValue'].get('fields', {}).items()}
    if 'arrayValue' in v: return [val(x) for x in v['arrayValue'].get('values', [])]
    return None

def da_stampare(col='ordini'):
    q = {'structuredQuery': {'from': [{'collectionId': col}],
         'where': {'fieldFilter': {'field': {'fieldPath': 'pr'}, 'op': 'EQUAL', 'value': {'booleanValue': False}}}, 'limit': 20}}
    r = http(BASE + ':runQuery', q, token=token())
    out = []
    for x in r:
        d = x.get('document')
        if not d: continue
        o = {k: val(v) for k, v in d.get('fields', {}).items()}
        o['_name'] = d['name']; o['_id'] = d['name'].split('/')[-1]
        out.append(o)
    return out

def segna(o, campi):
    mask = '&'.join('updateMask.fieldPaths=' + k for k in campi)
    fields = {}
    for k, v in campi.items():
        fields[k] = {'booleanValue': v} if isinstance(v, bool) else {'stringValue': str(v)}
    http(f"https://firestore.googleapis.com/v1/{o['_name']}?{mask}&currentDocument.exists=true", {'fields': fields}, method='PATCH', token=token())

def stato(ok, err=''):
    try:
        url = BASE + '/stampa/stato?updateMask.fieldPaths=ping&updateMask.fieldPaths=err&updateMask.fieldPaths=host'
        http(url, {'fields': {'ping': {'stringValue': datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ')}, 'err': {'stringValue': err[:120]}, 'host': {'stringValue': socket.gethostname()}}}, method='PATCH', token=token())
    except Exception as e:
        log('stato non aggiornato:', e)

# ---------- comanda ESC/POS (80 mm = 48 caratteri) ----------
W = 48
ESC, GS = b'\x1b', b'\x1d'
def t(s):
    s = str(s).replace('€', 'EUR').replace('’', "'").replace('“', '"').replace('”', '"')
    try:
        return s.encode('cp850')
    except UnicodeEncodeError:
        return unicodedata.normalize('NFKD', s).encode('ascii', 'ignore')
def eur(n): return ('%.2f' % float(n or 0)).replace('.', ',')
def wrap(s, w=W, ind=''):
    out, line = [], ''
    for word in str(s).split():
        if len(line) + len(word) + 1 > w:
            out.append(line); line = ind + word
        else:
            line = (line + ' ' + word) if line.strip() else (line + word)
    if line: out.append(line)
    return out or ['']
def riga(sx, dx, w=W):
    sx = str(sx); dx = str(dx)
    return sx[:w - len(dx) - 1].ljust(w - len(dx)) + dx

def comanda(o):
    b = bytearray()
    b += ESC + b'@' + ESC + b't\x02'          # reset + code page PC850 (lettere accentate)
    tipo = {'cons': 'CONSEGNA', 'asp': 'ASPORTO', 'tav': 'TAVOLO ' + str(o.get('tav', ''))}.get(o.get('tipo'), 'ORDINE')
    b += ESC + b'a\x01' + GS + b'!\x11' + t(tipo) + b'\n' + GS + b'!\x00'
    b += ESC + b'E\x01' + t('#' + o['_id'][:4].upper()) + ESC + b'E\x00' + b'\n'
    q = o.get('quando') or 'asap'
    b += GS + b'!\x01' + t('PRIMA POSSIBILE' if q == 'asap' else 'ALLE ' + q) + GS + b'!\x00' + b'\n'
    b += t(datetime.now().strftime('ricevuto %d/%m %H:%M')) + b'\n' + ESC + b'a\x00' + t('-' * W) + b'\n'
    if o.get('tipo') in ('cons', 'asp'):
        b += ESC + b'E\x01' + t(o.get('nome', '')) + ESC + b'E\x00' + b'  ' + t(o.get('tel', '')) + b'\n'
    if o.get('tipo') == 'cons':
        for l in wrap(f"{o.get('ind','')}, {o.get('zona','')}"):
            b += GS + b'!\x01' + t(l) + GS + b'!\x00' + b'\n'
        if o.get('cit'):
            for l in wrap('Citofono/piano: ' + o['cit']): b += t(l) + b'\n'
    if o.get('tipo') in ('cons', 'asp'): b += t('-' * W) + b'\n'
    for it in o.get('items', []):
        nome = f"{it.get('q',1)}x {it.get('n','')}" + (f" ({it['vl']})" if it.get('vl') else '')
        prezzo = eur(float(it.get('p', 0)) * int(it.get('q', 1)))
        ll = wrap(nome, W - 8)
        b += GS + b'!\x01' + ESC + b'E\x01'
        for i, l in enumerate(ll):
            b += t(riga(l, prezzo) if i == 0 else l) + b'\n'
        b += ESC + b'E\x00' + GS + b'!\x00'
        if it.get('ag'):
            b += ESC + b'E\x01'
            for l in wrap('+ ' + ', + '.join(it['ag']), W, '  '): b += t(l) + b'\n'
            b += ESC + b'E\x00'
        if it.get('no'):
            for l in wrap('>> ' + it['no'], W, '   '): b += t(l) + b'\n'
        if it.get('by'):
            b += t('   (' + it['by'] + ')') + b'\n'
    if o.get('note'):
        b += t('-' * W) + b'\n' + ESC + b'E\x01' + t('NOTE:') + ESC + b'E\x00' + b'\n'
        for l in wrap(o['note']): b += t(l) + b'\n'
    b += t('-' * W) + b'\n'
    if o.get('fee'): b += t(riga('Consegna', eur(o['fee']))) + b'\n'
    b += GS + b'!\x11' + t(riga('TOTALE', eur(o.get('tot')), W // 2)) + GS + b'!\x00' + b'\n'
    if o.get('tipo') == 'cons':
        if o.get('pag') == 'pos':
            b += ESC + b'E\x01' + t('PAGA CON POS - portare il POS') + ESC + b'E\x00' + b'\n'
        else:
            banc = float(o.get('banc') or 0)
            b += ESC + b'E\x01' + t('CONTANTI' + (f' - paga con {int(banc)} EUR, resto {eur(banc - float(o.get("tot", 0)))}' if banc else ' - importo esatto')) + ESC + b'E\x00' + b'\n'
    elif o.get('tipo') == 'asp':
        b += t('Paga al ritiro') + b'\n'
    b += b'\n\n\n\n' + GS + b'V\x42\x00'     # avanza e taglia
    return bytes(b)

def chiamata(c):
    b = bytearray()
    b += ESC + b'@' + ESC + b't\x02' + ESC + b'a\x01'
    b += GS + b'!\x11' + t('TAVOLO ' + str(c.get('tav', ''))) + b'\n'
    if c.get('mot') == 'conto':
        b += GS + b'!\x11' + t('IL CONTO') + b'\n' + GS + b'!\x01'
        pag = {'pos': 'paga con POS', 'contanti': 'paga in contanti', 'separati': 'conti separati'}.get(c.get('pag'), '')
        if pag: b += t(pag.upper()) + b'\n'
    else:
        b += GS + b'!\x11' + t('CAMERIERE') + b'\n'
    b += GS + b'!\x00' + t(datetime.now().strftime('%H:%M')) + b'\n' + ESC + b'a\x00'
    b += b'\n\n\n' + GS + b'V\x42\x00'
    return bytes(b)

def stampa(dati):
    with socket.create_connection((PRN_IP, PRN_PORT), timeout=10) as s:
        s.sendall(dati)

def test():
    o = {'_id': 'TEST0000', 'tipo': 'cons', 'quando': 'asap', 'nome': 'Prova stampa', 'tel': '333 0000000', 'ind': 'Via Roma 1', 'zona': 'Casamassima',
         'items': [{'q': 2, 'n': 'Black-Out Bigburger', 'vl': 'MENU', 'p': 19.9, 'no': 'senza cipolla'}, {'q': 1, 'n': 'Coca Cola', 'p': 3}],
         'fee': 2, 'tot': 44.8, 'pag': 'cont', 'banc': 50, 'note': 'Citofonare Rossi'}
    stampa(comanda(o)); log('stampa di prova inviata a', PRN_IP)

def main():
    log(f'ponte stampante avviato · stampante {PRN_IP}:{PRN_PORT}')
    ultimo_ping = 0
    while True:
        ora = datetime.now().hour
        attesa = 3 if (ora >= 17 or ora < 2) else 30      # in servizio controlla ogni 3 secondi
        try:
            for o in da_stampare():
                if o.get('s') == 'annullato':
                    segna(o, {'pr': True}); continue
                dati = comanda(o)
                for _ in range(COPIE): stampa(dati)
                segna(o, {'pr': True, 'prAt': datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ')})
                log('stampato ordine', o['_id'][:4].upper(), o.get('tipo'), o.get('tot'))
            for c in da_stampare('chiamate'):
                if c.get('s') != 'nuova':
                    segna(c, {'pr': True}); continue
                stampa(chiamata(c))
                segna(c, {'pr': True})
                log('stampata chiamata tavolo', c.get('tav'), c.get('mot'))
            if time.time() - ultimo_ping > 60:
                stato(True); ultimo_ping = time.time()
        except urllib.error.HTTPError as e:
            log('errore Firebase', e.code, e.read()[:200]); _tok['t'] = None; time.sleep(10)
        except urllib.error.URLError as e:
            log('internet non raggiungibile:', e); time.sleep(10)
        except (socket.timeout, ConnectionRefusedError, OSError) as e:
            log('stampante non raggiungibile:', e); stato(False, 'stampante non raggiungibile: ' + str(e)); time.sleep(10)
        except Exception as e:
            log('errore:', e); time.sleep(10)
        time.sleep(attesa)

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'test': test()
    else: main()
