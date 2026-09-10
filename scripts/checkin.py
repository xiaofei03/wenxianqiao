"""Account-scoped daily sign-in; no browser, no replay of uncertain writes."""
from datetime import datetime, timezone, timedelta
import json
import os
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

BEIJING = timezone(timedelta(hours=8))


def credit_record_today(html, today):
    """Observed /my/point columns: 时间, 积分, 说明; never infer from a balance."""
    from assist_bot import Page
    for table in Page(html).root.all('table'):
        headers = [n.text().strip() for n in table.all('th')]
        if headers != ['时间', '积分', '说明']:
            continue
        for row in table.all('tr'):
            cells = [n.text().strip() for n in row.all('td')]
            if len(cells) != 3 or cells[2] != '签到' or not re.fullmatch(r'\+?\d+', cells[1]):
                continue
            try:
                stamp = datetime.strptime(cells[0], '%Y-%m-%d %H:%M:%S')
            except ValueError:
                continue
            if stamp.date().isoformat() == today:
                return True
    return False


def checked_in_from_ledger(site, today):
    from assist_bot import Page, BASE
    route, visited = '/my/point', set()
    for _ in range(5):
        if route in visited:
            break
        visited.add(route)
        html = site.call(route)
        if credit_record_today(html, today):
            return True
        nexts = set()
        for a in Page(html).root.all('a'):
            if a.text().strip() not in ('下页', '下一页') and a.attrs.get('rel') != 'next':
                continue
            u = urlsplit(urljoin(BASE, a.attrs.get('href', '')))
            if u.netloc == urlsplit(BASE).netloc and u.path == '/my/point' and u.query:
                nexts.add(u.path + '?' + u.query)
        if len(nexts) != 1:
            break
        route = nexts.pop()
    return False


def page_state(html):
    from assist_bot import Page
    if not isinstance(html, str):
        return 'page_review'
    root = Page(html).root
    panels = list(root.all('div', 'fly-signin'))
    if len(panels) != 1:
        return 'page_review'
    panel = panels[0]
    buttons = [b for b in panel.all('button', 'btn-sign')
               if b.text().strip() == '今日打卡签到' and 'disabled' not in b.attrs]
    # Never confuse "已连续签到N天" or other users' activity with today's state.
    if not buttons and re.search(r'(?:今日|今天)已(?:签到|打卡)', panel.text()):
        return 'done'
    return 'needed' if len(buttons) == 1 else 'page_review'


class DailyCheckin:
    def __init__(self, root, clock=lambda: datetime.now(BEIJING)):
        self.path = Path(root) / 'checkin-state.json'
        self.clock = clock
        self.last_poll = None

    def due(self, immediate=False):
        now = self.clock().astimezone(BEIJING)
        if not immediate and now.hour < 8:
            return False
        if self.last_poll == now.date().isoformat():
            return False
        return True

    def save(self, record):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp = self.path.with_suffix('.tmp')
        with temp.open('w', encoding='utf-8') as stream:
            json.dump(record, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, self.path)

    def run(self, site, enabled=lambda: True):
        today = self.clock().astimezone(BEIJING).date().isoformat()
        self.last_poll = today
        prior = {}
        if self.path.exists():
            try:
                prior = json.loads(self.path.read_text())
                if not isinstance(prior, dict):
                    raise ValueError()
            except (ValueError, OSError):
                return {'status': 'state_review', 'date': today}
        if prior.get('date') != today:
            prior = {}
        if prior.get('status') in ('checked_in', 'already_checked_in'):
            return prior
        state = page_state(site.call('/'))
        if state == 'page_review':
            try:
                if checked_in_from_ledger(site, today):
                    state = 'done'
            except Exception:
                pass  # Unknown remains unknown; this branch never submits a sign-in.
        if state == 'done':
            result = dict(date=today, status='already_checked_in')
            self.save(result)
            return result
        if prior.get('attempted'):
            return dict(date=today, status='uncertain')
        if state != 'needed':
            return dict(date=today, status='page_review')
        if not enabled():
            return dict(date=today, status='disabled')
        # A day rollover during the read must not charge a write to the wrong day.
        if self.clock().astimezone(BEIJING).date().isoformat() != today:
            return dict(date=today, status='day_changed')
        result = dict(date=today, status='uncertain', attempted=True)
        self.save(result)
        try:
            # The website uses GET for this mutation. Bypass generic read retries.
            reply = json.loads(site._call_once('/user/sign'))
            data = reply.get('data', {})
            if (type(reply.get('code')) is int and reply['code'] == 0
                    and isinstance(data, dict) and type(data.get('signpoint')) is int
                    and data['signpoint'] >= 0 and type(data.get('signcount')) is int):
                result.update(status='checked_in', points=data['signpoint'])
            else:
                if page_state(site.call('/')) == 'done':
                    result['status'] = 'already_checked_in'
        except Exception:
            # Persisted uncertainty prevents duplicate writes across app restarts.
            pass
        self.save(result)
        return result
