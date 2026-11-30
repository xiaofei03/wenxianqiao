"""Verified public routing for the two known OSS upload buckets on Fake-IP TUNs."""
from functools import partial
import http.client
import ipaddress
import json
import urllib.parse
import urllib.request


FAKE_NETWORKS = (ipaddress.ip_network('198.18.0.0/15'), ipaddress.ip_network('fdfe:dcba:9876::/64'))
RESOLVERS = ('https://223.5.5.5/resolve', 'https://223.6.6.6/resolve')


def public_address(ip):
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or getattr(ip, 'is_site_local', False))


def tun_answers(addresses):
    saw_fake = False
    for ip in addresses:
        if any(ip in net for net in FAKE_NETWORKS):
            saw_fake = True
        elif not public_address(ip):
            return False
    return saw_fake


def answer_address(host, result):
    question = result.get('Question')
    if isinstance(question, dict):
        question = [question]
    if (result.get('Status') != 0 or result.get('TC') or not isinstance(question, list)
            or len(question) != 1 or question[0].get('type') != 1
            or question[0]['name'].rstrip('.').lower() != host):
        raise ValueError('invalid DNS answer')
    name = host
    answers = result.get('Answer', [])
    for _ in range(9):
        records = [r for r in answers if r['name'].rstrip('.').lower() == name]
        aliases = {r['data'].rstrip('.').lower() for r in records if r['type'] == 5}
        addresses = [ipaddress.IPv4Address(r['data']) for r in records if r['type'] == 1]
        if addresses and not aliases and all(public_address(ip) for ip in addresses):
            return str(addresses[0])
        if addresses or len(aliases) != 1:
            break
        name = aliases.pop()
    raise ValueError('no verified public address')


def resolve_public(host, opener):
    """Send just a DNS question to a fixed HTTPS resolver, never an OSS ticket."""
    query = '?' + urllib.parse.urlencode({'name': host, 'type': 'A'})
    for resolver in RESOLVERS:
        req = urllib.request.Request(resolver + query, headers={'Accept':'application/dns-json'})
        try:
            with opener.open(req, timeout=5) as response:
                raw = response.read(32769)
                if len(raw) <= 32768:
                    return answer_address(host, json.loads(raw))
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError):
            continue
    raise ValueError('public resolution unavailable')


class StorageConnection(http.client.HTTPSConnection):
    def __init__(self, host, *, bucket, address, **kwargs):
        super().__init__(host, **kwargs)
        self.bucket = bucket
        self.address = address

    def connect(self):
        # Keep the configured forward proxy, if any. The actual destination of
        # both direct connections and CONNECT tunnels is the verified numeric IP.
        if self._tunnel_host:
            if (self._tunnel_host, self._tunnel_port) != (self.bucket, 443):
                raise ValueError('unexpected tunnel destination')
            headers = {k:v for k,v in self._tunnel_headers.items() if k.lower() != 'host'}
            self.set_tunnel(self.address, 443, headers)
        else:
            if (self.host, self.port) != (self.bucket, 443):
                raise ValueError('unexpected storage destination')
            self.host = self.address
        http.client.HTTPConnection.connect(self)
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.bucket)


class StorageHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, bucket, address):
        super().__init__()
        if not public_address(ipaddress.IPv4Address(address)):
            raise ValueError('storage address must be public')
        self.connection = partial(StorageConnection, bucket=bucket, address=address)

    def https_open(self, req):
        return self.do_open(self.connection, req)
