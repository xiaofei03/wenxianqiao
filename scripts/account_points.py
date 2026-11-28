"""Bounded read-only account polling, with no fabricated zero balances."""
import re
import time
from urllib.parse import urlsplit, urljoin, parse_qs
from assist_bot import Page, BASE, Halt, detail_access_guard
from product_contract import DEFAULTS


def balance(html):
    root = Page(html).root
    values = [n.text().strip() for n in root.all() if n.attrs.get('id') == 'point-has']
    if len(values) != 1 or not re.fullmatch(r'\d+', values[0]):
        detail_access_guard(root, html)
        raise ValueError('balance_unknown')
    return int(values[0])


def pending_page(html):
    root = Page(html).root
    tables = []
    for t in root.all('table'):
        heads = [n.text().strip() for n in t.all('th')]
        s = [i for i, h in enumerate(heads) if h in ('状态', '审核状态', '应助状态')]
        r = [i for i, h in enumerate(heads) if h in ('积分', '奖励积分', '悬赏积分')]
        if len(s) == len(r) == 1:
            tables.append((t, s[0], r[0]))
    if len(tables) != 1:
        detail_access_guard(root, html)
        raise ValueError('pending_schema_unknown')
    table, si, ri = tables[0]
    rows = {}
    for row in table.all('tr'):
        cells = list(row.all('td'))
        if not cells:
            continue
        if len(cells) <= max(si, ri):
            if row.text().strip() in ('暂无数据', '暂无记录'):
                continue
            raise ValueError('incomplete_row')
        state = cells[si].text().strip()
        if state in ('已采纳', '已通过', '已驳回', '未采纳', '已拒绝', '已关闭'):
            continue
        if state != '待审核':
            raise ValueError('unknown_status')
        ids = set()
        for a in row.all('a'):
            u = urlsplit(urljoin(BASE, a.attrs.get('href', '')))
            if u.netloc == urlsplit(BASE).netloc and u.path == '/assist/detail':
                ids.update(parse_qs(u.query).get('id', []))
        value = cells[ri].text().strip()
        if len(ids) != 1 or not re.fullmatch(r'\d+(?:\s*积分)?', value):
            raise ValueError('unknown_reward')
        ident = ids.pop()
        value = int(re.match(r'\d+', value)[0])
        if ident in rows and rows[ident] != value:
            raise ValueError('conflicting_reward')
        rows[ident] = value
    nexts = set()
    for a in root.all('a'):
        if a.text().strip() not in ('下一页', '下页') and a.attrs.get('rel') != 'next':
            continue
        u = urlsplit(urljoin(BASE, a.attrs.get('href', '')))
        if u.netloc != urlsplit(BASE).netloc or u.path != '/my/assist-give' or not u.query:
            raise ValueError('unknown_pagination')
        nexts.add(u.path + '?' + u.query)
    if len(nexts) > 1:
        raise ValueError('ambiguous_pagination')
    return rows, next(iter(nexts), None)


class AccountPoints:
    def __init__(self):
        self.next_balance = self.next_pending = 0
        self.path = None
        self.records = {}
        self.visited = set()
        self.last_balance = float('-inf')

    def tick(self, site, emit, busy=False):
        now = time.monotonic()
        interval = DEFAULTS['balance_busy_seconds'] if busy else DEFAULTS['balance_idle_seconds']
        if now >= self.next_balance and now-self.last_balance >= interval:
            self.next_balance = now + interval
            try:
                emit('points', field='current', value=balance(site.call('/assist/create')), ok=True)
                self.last_balance = time.monotonic()
                self.next_balance = time.monotonic() + interval
            except Exception as exc:
                if isinstance(exc, Halt) and 'login' in str(exc):
                    raise
                emit('points', field='current', ok=False)
                self.next_balance = time.monotonic() + 60
            return
        if now < self.next_pending:
            return
        if busy:
            return  # Reward statistics must not hold up an active delivery.
        self.next_pending = now + 15
        path = self.path or '/my/assist-give'
        try:
            if path in self.visited or len(self.visited) >= 20:
                raise ValueError('pagination_limit')
            rows, following = pending_page(site.call(path))
            self.visited.add(path)
            for key, value in rows.items():
                if key in self.records and self.records[key] != value:
                    raise ValueError('changed_reward')
                self.records[key] = value
            self.path = following
            if following:
                return
            emit('points', field='pending', value=sum(self.records.values()), ok=True)
        except Exception as exc:
            if isinstance(exc, Halt) and 'login' in str(exc):
                raise
            emit('points', field='pending', ok=False)
        self.next_pending = now + 300
        self.path = None
        self.records.clear()
        self.visited.clear()
