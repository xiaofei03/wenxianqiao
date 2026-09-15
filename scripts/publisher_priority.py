"""Observed, DOI-deduplicated retrieval performance; not promised probabilities."""
import math
import re
import time

def publisher_key(value):
    key = re.sub(r'\s+', ' ', str(value or '').strip().lower())[:120]
    if key in ('doi', 'unknown', 'none') or '精准应助' in key or '该求助拥有' in key:
        return ''
    return key

def priority_weight(row):
    """Small, sample-shrunk signal, not a promised probability or hard ranking."""
    n=max(0,row.get('samples',0))
    return max(-5,min(5,10*(row.get('pdf_rate',.5)-.5)*n/(n+30)))

def lower_bound(success, total):
    if not total:
        return 0.0
    z=1.96; p=success/total
    return (p+z*z/(2*total)-z*math.sqrt(p*(1-p)/total+z*z/(4*total*total)))/(1+z*z/total)

class PublisherStats:
    def __init__(self, db):
        self.db=db
        db.execute('CREATE TABLE IF NOT EXISTS publisher_trials (doi TEXT PRIMARY KEY,publisher TEXT,pdf_ok INTEGER,uploaded INTEGER,seconds REAL,updated REAL)')
        db.commit()

    def record(self, doi, publisher, status, seconds, uploaded=False, reused=False):
        publisher=publisher_key(publisher)
        if not publisher or not doi or status not in ('ready','no_verified_pdf','lookup_timeout','lookup_failed','download_retry_exhausted'):
            return
        with self.db:
            # A cache/recovery cycle updates the outcome, not the original lookup
            # measurement. Missing measurements are NULL, never a false 0s win.
            seconds = seconds if isinstance(seconds,(int,float)) and math.isfinite(seconds) and seconds>0 else None
            if reused:
                self.db.execute('''INSERT INTO publisher_trials VALUES (?,?,?,?,?,?)
                    ON CONFLICT(doi) DO UPDATE SET pdf_ok=MAX(pdf_ok,excluded.pdf_ok),
                    uploaded=MAX(uploaded,excluded.uploaded),updated=excluded.updated,
                    seconds=CASE WHEN seconds>0 THEN seconds ELSE excluded.seconds END''',
                    (doi.lower(),publisher,int(status=='ready'),int(uploaded),seconds,time.time()))
            else:
                self.db.execute('INSERT OR REPLACE INTO publisher_trials VALUES (?,?,?,?,?,?)',
                    (doi.lower(),publisher,int(status=='ready'),int(uploaded),seconds,time.time()))
            self.db.execute('DELETE FROM publisher_trials WHERE doi NOT IN (SELECT doi FROM publisher_trials ORDER BY updated DESC LIMIT 2000)')

    def summary(self):
        rows=self.db.execute('SELECT publisher,COUNT(*),SUM(pdf_ok),SUM(uploaded),AVG(CASE WHEN seconds>0 THEN seconds END) FROM publisher_trials GROUP BY publisher').fetchall()
        return {p:dict(samples=n,pdf_success=ok,uploaded=up,pdf_rate=ok/n,
                      mean_seconds=round(seconds,2) if seconds is not None else None,lower95=lower_bound(ok,n),
                      high_confidence=n>=30 and lower_bound(ok,n)>=.9) for p,n,ok,up,seconds in rows if publisher_key(p)}
