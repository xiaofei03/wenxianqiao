"""Opt-in offline frozen-engine lifecycle probe. Fresh directory; no site writes."""
import hashlib
import json
import os
import sys
import time


def block_network():
    def audit(event, args):
        if event in ('socket.connect', 'socket.getaddrinfo'):
            raise RuntimeError('offline_probe_network_forbidden')
    sys.addaudithook(audit)


def make_worker(base, root):
    if root.exists():
        raise ValueError('offline_probe_requires_new_directory')
    os.environ['BOOKBRIDGE_OFFLINE_PROBE'] = '1'
    os.environ['SCANSCI_CONFIG'] = str(root/'no-provider-config.json')
    for key in tuple(os.environ):
        if key.endswith('_API_KEY') or key in ('ABLESCI_PASSWORD','ABLESCI_USERNAME'):
            os.environ.pop(key,None)
    block_network()
    import assist_bot as bot
    class OfflineWorker(base):
        def invitation_check(self, force=False):
            # This mode accepts only synthetic offline commands below and
            # explicitly forbids network sockets. It cannot reach user data.
            return True

        def invitation_watch(self):
            return

        def accept(self, command):
            if not isinstance(command,dict) or command.get('action') not in ('configure','start','stop','shutdown'):
                self.emit('error',reason='offline_probe_command_rejected')
                return
            return super().accept(command)

        def run(self, command):
            hours, _, _ = self.options(command)
            end = time.monotonic() + min(hours*3600, 120)
            self.status('running')
            count = 0
            while time.monotonic() < end and not bot.STOP.is_set():
                if count < 3:
                    paper = self.root/f'fixture-{time.monotonic_ns()}'
                    cache = paper/'metadata-cache'
                    cache.mkdir(parents=True)
                    doi = '10.0000/offline-lifecycle'
                    meta = dict(doi=doi,title='Synthetic offline dataset',licenses=[],
                                metadata_source='Crossref',resource_type='dataset')
                    (cache/(hashlib.sha256(doi.encode()).hexdigest()+'.json')).write_text(
                        json.dumps(dict(at=time.time(),metadata=meta)),encoding='utf-8')
                    result = bot.lookup_child(paper,doi,end,10)
                    if result.get('status') != 'unsupported_resource':
                        raise RuntimeError('offline_probe_child_failed')
                    count += 1
                    self.emit('probe_lookup', count=count, result=result['status'])
                bot.STOP.wait(.1)
            self.status('stopped' if bot.STOP.is_set() else 'completed',
                        self.stop_reason if bot.STOP.is_set() else 'duration_complete')
    return OfflineWorker(root)
