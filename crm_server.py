#!/usr/bin/env python3
"""
CRM Server — הרל גלבוע
הרץ עם: python3 crm_server.py
"""

import http.server
import urllib.request
import urllib.parse
import json
import os
import sys
import webbrowser
import threading
import socketserver
import base64
import smtplib
import datetime
from email.mime.text import MIMEText
from email.header import Header
from html import escape as _esc

import os
PORT = int(os.environ.get('PORT', 8765))
HTML_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'harel_crm_app.html')


class CRMHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # suppress logs

    def do_OPTIONS(self):
        self.send_response(200)
        self._cors_headers()
        self.end_headers()

    def _cors_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PATCH, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Authorization, Content-Type, Notion-Version')

    def _auth_ok(self):
        user, pw = os.environ.get('BASIC_AUTH_USER'), os.environ.get('BASIC_AUTH_PASS')
        if not (user and pw):
            return True
        h = self.headers.get('Authorization', '')
        if h.startswith('Basic '):
            try:
                if base64.b64decode(h[6:]).decode() == f'{user}:{pw}':
                    return True
            except Exception:
                pass
        self.send_response(401)
        self.send_header('WWW-Authenticate', 'Basic realm="CRM"')
        self.end_headers()
        return False

    def do_GET(self):
        if self.path.startswith('/weekly-report'):
            return self._weekly()
        if self.path.startswith('/ping'):
            self.send_response(200); self.end_headers(); self.wfile.write(b'ok'); return
        if not self._auth_ok():
            return
        if self.path == '/' or self.path == '/index.html':
            # Try local file first, fallback to remote
            if os.path.exists(HTML_FILE):
                try:
                    with open(HTML_FILE, 'rb') as f:
                        content = f.read()
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self._cors_headers()
                    self.end_headers()
                    self.wfile.write(content)
                    return
                except Exception:
                    pass
            self.send_error(404, f'לא נמצא קובץ: {HTML_FILE}')
        elif self.path == '/reload':
            # Special endpoint - reload HTML from file
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain')
            self._cors_headers()
            self.end_headers()
            self.wfile.write(b'ok')
        else:
            self.send_error(404)

    def do_POST(self):
        self._proxy_notion()

    def do_PATCH(self):
        self._proxy_notion()

    def do_DELETE(self):
        self._proxy_notion()

    def _weekly(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        key = os.environ.get('WEEKLY_KEY')
        if not key or q.get('key', [''])[0] != key:
            self.send_response(403); self.end_headers(); self.wfile.write(b'forbidden'); return
        try:
            subject, html = build_report()
            if q.get('preview'):
                out, ctype = html.encode('utf-8'), 'text/html; charset=utf-8'
            else:
                send_mail(subject, html)
                out, ctype = b'sent', 'text/plain'
            self.send_response(200)
        except Exception as e:
            out, ctype = ('error: %s' % e).encode('utf-8'), 'text/plain; charset=utf-8'
            self.send_response(500)
        self.send_header('Content-Type', ctype)
        self.end_headers()
        self.wfile.write(out)

    def _proxy_notion(self):
        if not self.path.startswith('/notion/'):
            self.send_error(404)
            return
        if not self._auth_ok():
            return

        notion_path = self.path[len('/notion'):]
        notion_url = 'https://api.notion.com/v1' + notion_path

        content_length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_length) if content_length else None

        headers = {}
        for key in ['Authorization', 'Content-Type', 'Notion-Version']:
            val = self.headers.get(key)
            if val:
                headers[key] = val

        try:
            req = urllib.request.Request(notion_url, data=body, headers=headers, method=self.command)
            with urllib.request.urlopen(req) as res:
                response_body = res.read()
                self.send_response(res.status)
                self.send_header('Content-Type', 'application/json')
                self._cors_headers()
                self.end_headers()
                self.wfile.write(response_body)
        except urllib.error.HTTPError as e:
            error_body = e.read()
            self.send_response(e.code)
            self.send_header('Content-Type', 'application/json')
            self._cors_headers()
            self.end_headers()
            self.wfile.write(error_body)
        except Exception as e:
            self.send_response(500)
            self.send_header('Content-Type', 'application/json')
            self._cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({'error': str(e)}).encode())


# ---------------- דיווח שבועי ----------------
DB_PROJECTS = '462d1169d9814c3a806c843f53703942'
DB_SUPPLIERS = 'e3c62c03be9042c5b28d001293746fc2'


def notion_query(db):
    token = os.environ['NOTION_TOKEN']
    out, cursor = [], None
    while True:
        body = {'page_size': 100}
        if cursor:
            body['start_cursor'] = cursor
        req = urllib.request.Request(
            f'https://api.notion.com/v1/databases/{db}/query',
            data=json.dumps(body).encode(),
            headers={'Authorization': 'Bearer ' + token, 'Notion-Version': '2022-06-28', 'Content-Type': 'application/json'},
            method='POST')
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.loads(r.read())
        out += d.get('results', [])
        if not d.get('has_more'):
            return out
        cursor = d.get('next_cursor')


def _p(page, name):
    v = page.get('properties', {}).get(name) or {}
    t = v.get('type')
    if t == 'title': return ''.join(x.get('plain_text', '') for x in v['title'])
    if t == 'rich_text': return ''.join(x.get('plain_text', '') for x in v['rich_text'])
    if t in ('select', 'status'): return (v.get(t) or {}).get('name', '')
    if t == 'number': return v['number'] or 0
    if t == 'date': return ((v.get('date') or {}).get('start') or '')[:10]
    if t == 'checkbox': return bool(v.get('checkbox'))
    if t == 'relation': return [r['id'] for r in v['relation']]
    return ''


def _nid(x):
    return x.replace('-', '').lower()


def biz_days(a, b):
    n, d = 0, a
    while d < b:
        d += datetime.timedelta(days=1)
        if d.weekday() not in (4, 5):
            n += 1
    return n


def build_report(pages=None, sups=None, today=None):
    pages = notion_query(DB_PROJECTS) if pages is None else pages
    sups = notion_query(DB_SUPPLIERS) if sups is None else sups
    if today is None:
        try:
            from zoneinfo import ZoneInfo
            today = datetime.datetime.now(ZoneInfo('Asia/Jerusalem')).date()
        except Exception:
            today = datetime.date.today()
    D = lambda s: datetime.date.fromisoformat(s) if s else None
    supsum = {}
    for s in sups:
        v = float(_p(s, 'סכום מכירה — רכישה') or 0)
        for pid in _p(s, 'פרויקט'):
            supsum[_nid(pid)] = supsum.get(_nid(pid), 0) + v
    P = []
    for pg in pages:
        P.append(dict(id=_nid(pg['id']), name=_p(pg, 'שם פרויקט') or '—', status=_p(pg, 'סטטוס'),
                      biz=_p(pg, 'סטטוס עסקי') or 'בתהליך', offer=float(_p(pg, 'סכום הצעה') or 0),
                      parent=_nid(_p(pg, 'פרויקט אב') or ''), shoot=D(_p(pg, 'מועד צילום')),
                      entry=D(_p(pg, 'תאריך הזנה')), follow=D(_p(pg, 'תאריך פולואפ')),
                      pay=bool(_p(pg, 'ממתין לתשלום')), reason=_p(pg, 'סיבת נפילה')))
    kids = {}
    for p in P:
        if p['parent']:
            kids.setdefault(p['parent'], []).append(p)
    tops = [p for p in P if not p['parent']]

    def offer(p):
        k = kids.get(p['id'])
        return sum(offer(c) for c in k) if k else p['offer']

    def income(p):
        return offer(p) + supsum.get(p['id'], 0) + sum(income_sup(c) for c in kids.get(p['id'], []))

    def income_sup(c):
        return supsum.get(c['id'], 0) + sum(income_sup(x) for x in kids.get(c['id'], []))

    def biz(p):
        k = kids.get(p['id'])
        if not k: return p['biz']
        b = [c['biz'] for c in k]
        return 'לא נסגר' if all(x == 'לא נסגר' for x in b) else ('בתהליך' if 'בתהליך' in b else 'נסגר')

    open_p = [p for p in tops if biz(p) == 'בתהליך']
    nxt = today + datetime.timedelta(days=7)
    leaves = [p for p in P if p['id'] not in kids]
    follow = sorted([p for p in leaves if p['follow'] and p['follow'] <= today and p['biz'] == 'בתהליך'], key=lambda p: p['follow'])
    shoots = sorted([p for p in leaves if p['shoot'] and today <= p['shoot'] <= nxt and p['biz'] != 'לא נסגר'], key=lambda p: p['shoot'])
    edit = [p for p in leaves if p['status'] == 'ממתין לעריכה']
    pay = [p for p in leaves if p['pay'] and p['biz'] != 'לא נסגר']
    stale = sorted([p for p in open_p if p['entry'] and (today - p['entry']).days >= 7 and p['status'] in ('שיחה נכנסת', 'הצעה נשלחה')], key=lambda p: p['entry'])
    closed = sum(income(p) for p in tops if biz(p) == 'נסגר')
    pipe = sum(offer(p) for p in open_p)
    fm = lambda n: '₪{:,.0f}'.format(n)

    def sec(title, rows):
        body = ''.join('<li>%s</li>' % r for r in rows) if rows else '<li style="color:#999">אין</li>'
        return '<h3 style="margin:18px 0 6px;font-size:14px">%s (%d)</h3><ul style="margin:0;padding-right:18px">%s</ul>' % (title, len(rows), body)

    n = lambda p: _esc(p['name'])
    html = '<div dir="rtl" style="font-family:Arial,sans-serif;font-size:13px;color:#111;max-width:640px">'
    html += '<h2 style="font-size:16px;margin:0 0 4px">דיווח שבועי — %s</h2>' % today.strftime('%d.%m.%Y')
    html += '<div style="color:#555">פייפליין פתוח: <b>%s</b> (%d הצעות) · הכנסה שנסגרה: <b>%s</b></div>' % (fm(pipe), len(open_p), fm(closed))
    html += sec('פולואפים שהגיע זמנם', ['%s — %s' % (n(p), p['follow'].strftime('%d.%m')) for p in follow])
    html += sec('צילומים ב-7 הימים הקרובים', ['%s — %s' % (n(p), p['shoot'].strftime('%d.%m')) for p in shoots])
    html += sec('ממתין לעריכה', ['%s — צילום לפני %d ימי עסקים' % (n(p), biz_days(p['shoot'], today)) if p['shoot'] else n(p) for p in edit])
    html += sec('ממתין לתשלום', ['%s — %s' % (n(p), fm(income(p))) for p in pay])
    html += sec('הצעות פתוחות מעל 7 ימים', ['%s — %s · %d ימים' % (n(p), fm(offer(p)), (today - p['entry']).days) for p in stale])
    html += '</div>'
    return 'דיווח שבועי CRM — %s' % today.strftime('%d.%m.%Y'), html


def send_mail(subject, html):
    host, to = os.environ['SMTP_HOST'], os.environ['REPORT_TO']
    user, pw = os.environ.get('SMTP_USER', ''), os.environ.get('SMTP_PASS', '')
    port = int(os.environ.get('SMTP_PORT', 587))
    frm = os.environ.get('REPORT_FROM') or user
    m = MIMEText(html, 'html', 'utf-8')
    m['Subject'] = Header(subject, 'utf-8'); m['From'] = frm; m['To'] = to
    with smtplib.SMTP(host, port, timeout=30) as srv:
        srv.starttls()
        if user: srv.login(user, pw)
        srv.sendmail(frm, [to], m.as_string())


def open_browser():
    import time
    time.sleep(0.8)
    webbrowser.open(f'http://localhost:{PORT}')


if __name__ == '__main__':
    if not os.path.exists(HTML_FILE):
        print(f'שגיאה: לא נמצא קובץ harel_crm_app.html באותה תיקייה')
        input('לחץ Enter לסיום...')
        sys.exit(1)

    print(f'━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
    print(f'  CRM — הרל גלבוע')
    print(f'  http://localhost:{PORT}')
    print(f'  Ctrl+C לעצירה')
    print(f'━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')

    if not os.environ.get('PORT'):
        threading.Thread(target=open_browser, daemon=True).start()

    http.server.ThreadingHTTPServer.allow_reuse_address = True
    with http.server.ThreadingHTTPServer(('', PORT), CRMHandler) as httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print('\nהשרת נעצר.')
