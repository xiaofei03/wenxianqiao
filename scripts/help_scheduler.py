"""Bounded cooperative discovery. Only the owning thread touches session/SQLite.

Polling progresses while PDF subprocesses work, not during an atomic site write.
No daemon, additional cookie jar, inferred pagination URL or increased concurrency.
"""
from collections import OrderedDict
from pathlib import Path
import time
from urllib.parse import urlsplit, urljoin, parse_qs

import assist_bot as bot


def next_page(html, current=1):
    for link in bot.Page(html).root.all('a'):
        url = urlsplit(urljoin(bot.BASE, link.attrs.get('href', '')))
        query = parse_qs(url.query)
        if (url.scheme == 'https' and url.netloc == urlsplit(bot.BASE).netloc
                and url.path == '/assist/index' and set(query) <= {'status', 'page'}
                and query.get('status') == ['waiting']
                and query.get('page') == [str(current + 1)]):
            return url.path + '?' + url.query
    return None


class Scheduler:
    def __init__(self, site, ledger, live, clock=None):
        self.site, self.ledger, self.live, self.clock = site, ledger, live, clock or time.monotonic
        self.new, self.old = OrderedDict(), OrderedDict()
        self.latest_at = self.history_at = float('-inf')
        self.cursor, self.page = None, 1
        self.turn = 0
        self.negative = OrderedDict()
        self.active_ids = set()
        self.partial = OrderedDict()
        self.verified = {}
        self.saved_at = float('-inf')
        from publisher_priority import PublisherStats
        self.publisher_stats = PublisherStats(ledger.db)
        self.performance = self.publisher_stats.summary()
        self.stats_at = self.clock()
        self.aged = OrderedDict()

    def age_new(self):
        for ident, entry in list(self.new.items()):
            if self.clock()-entry['discovered_at'] >= 60:
                self.new.pop(ident)
                entry['lane']='old'
                self.old.setdefault(ident,entry)
                self.aged[ident]=self.clock()
        while len(self.old)>100:
            self.old.popitem(last=False)
        while len(self.aged)>1000:
            self.aged.popitem(last=False)

    def rank(self, entry):
        from publisher_priority import publisher_key, priority_weight
        row=self.performance.get(publisher_key(entry.get('publisher_hint')), {})
        age=max(0,self.clock()-entry['discovered_at'])
        score=(40 if entry.get('pdf_hint') else 0)+min(age,60)*.5+priority_weight(row)
        return (score,-entry['discovered_at'])

    def prune_partials(self):
        for ident, (folder, expiry, size) in list(self.partial.items()):
            if expiry <= self.clock():
                self.verified.pop(ident,None)
                self.partial.pop(ident)[0].cleanup()
        while sum(x[2] for x in self.partial.values()) > 200 * 1024 * 1024 or len(self.partial) > 20:
            ident, value = self.partial.popitem(last=False)
            self.verified.pop(ident,None)
            value[0].cleanup()

    def take_partial(self, ident):
        self.prune_partials()
        self.verified.pop(ident,None)
        value = self.partial.pop(ident, None)
        return value[0] if value else None

    def keep_partial(self, ident, folder):
        self.verified.pop(ident,None)
        old = self.partial.pop(ident, None)
        if old:
            old[0].cleanup()
        size = sum(p.stat().st_size for p in Path(folder.name).rglob('*') if p.is_file())
        self.partial[ident] = (folder, self.clock() + 1800, size)
        self.prune_partials()

    def keep_verified(self, ident, folder, artifact):
        self.keep_partial(ident, folder)
        if ident in self.partial:
            self.verified[ident] = dict(artifact)

    def take_verified(self, ident, allow_unverified):
        self.prune_partials()
        artifact = self.verified.pop(ident,None)
        value = self.partial.get(ident)
        if not artifact or not value:
            return None
        path = Path(artifact.get('pdf','')).resolve()
        if (not path.is_relative_to(Path(value[0].name).resolve()) or not path.is_file()
                or (artifact.get('sharing_policy') == 'user_requested_unverified' and not allow_unverified)):
            return None
        self.partial.pop(ident)
        return value[0],artifact

    def close(self):
        self.verified.clear()
        while self.partial:
            _, value = self.partial.popitem()
            value[0].cleanup()

    def add(self, rows, lane):
        self.age_new()
        for row in rows:
            target = self.new if lane == 'new' else self.old
            ident = row['id']
            if ident in self.active_ids or not self.ledger.runnable(ident, self.live):
                continue
            if lane == 'old' and ident in self.new:
                continue
            if lane == 'new':
                if ident in self.aged:
                    target=self.old
                else:
                    self.old.pop(ident, None)
            target.setdefault(ident, dict(id=ident, title=str(row.get('title', ''))[:300],
                publisher_hint=str(row.get('publisher_hint', ''))[:120],
                pdf_hint=row.get('pdf_hint') is True,
                discovered_at=row.get('discovered_at',self.clock()), lane='old' if target is self.old else 'new'))
            while len(target) > (200 if lane == 'new' else 100):
                target.popitem(last=False)

    def tick(self, history=False):
        self.age_new()
        if self.clock()-self.stats_at>=120:
            self.performance=self.publisher_stats.summary()
            self.stats_at=self.clock()
        self.prune_partials()
        if bot.STOP.is_set():
            return
        now = self.clock()
        if history and now-self.saved_at >= 30:
            # Local-only recovery sweep; no extra website call and no wait in UI.
            self.add(self.ledger.candidates([],self.live,20),'old')
            self.saved_at=now
        if now - self.latest_at >= 30:
            self.add(bot.scan_filtered(self.site, []), 'new')
            self.latest_at = self.clock()
            if self.cursor is None:
                cursor = getattr(self.site, 'waiting_next', None)
                self.cursor = cursor if isinstance(cursor, str) else None
                self.page = 1
            # One website read per tick: let newly completed PDFs be handled
            # before reading history as well.
            return
        if history and now - self.history_at >= 120:
            # Resume a bounded number of saved read-only failures as old work.
            self.add(self.ledger.candidates([], self.live, 20), 'old')
            if self.cursor:
                html = self.site.call(self.cursor)
                self.add(bot.scan_page(html), 'old')
                self.page += 1
                self.cursor = next_page(html, self.page) if self.page < 50 else None
            self.history_at = self.clock()

    def take(self, limit=6, fresh_only=False):
        self.age_new()
        chosen = []
        while len(chosen) < limit and (self.new or self.old):
            # Four new opportunities then one old; idle capacity serves either.
            lane = self.old if self.turn % 5 == 4 else self.new
            if fresh_only:
                if not self.new:
                    break
                lane=self.new
            if not lane:
                lane = self.new if self.new else self.old
            # Every fifth selection explores oldest work; otherwise rank evidence.
            if lane is self.new and self.turn % 5 != 4:
                ident=max(lane,key=lambda k:self.rank(lane[k]))
                entry=lane.pop(ident)
            else:
                _, entry = lane.popitem(last=False)
            if entry['id'] not in self.active_ids and self.ledger.runnable(entry['id'], self.live):
                chosen.append(entry)
                self.turn += 1
        return chosen

    def invalidate(self, ident):
        """A detail-confirmed rejection removes both queued copies immediately."""
        self.new.pop(ident, None)
        self.old.pop(ident, None)
        self.verified.pop(ident,None)
        value = self.partial.pop(ident, None)
        if value:
            value[0].cleanup()

    def cached_failure(self, doi):
        key = doi.lower()
        entry = self.negative.get(key)
        if entry and entry[0] > self.clock():
            self.negative.move_to_end(key)
            return dict(entry[1], doi=doi, cached_failure=True)
        self.negative.pop(key, None)
        return None

    def remember(self, doi, artifact):
        state = artifact['status']
        # Never cache identity/rights decisions as positive upload permission.
        ttl = 300 if state in ('metadata_lookup_failed', 'lookup_failed', 'lookup_timeout') else 21600
        if artifact.get('diagnostics',{}).get('transient_failure'):
            ttl = 300
        if state not in ('no_verified_pdf', 'metadata_lookup_failed', 'lookup_failed', 'lookup_timeout'):
            return
        self.negative[doi.lower()] = (self.clock() + ttl, {'status': state, 'reason': artifact.get('reason', '')})
        self.negative.move_to_end(doi.lower())
        while len(self.negative) > 512:
            self.negative.popitem(last=False)
