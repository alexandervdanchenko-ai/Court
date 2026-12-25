"""Reviewed fixed direct-TLS loopback config; no reverse proxy or forwarding."""
import ssl
from private_staff_pilot import CERT, TLS_KEY

bind = "127.0.0.1:8443"
workers = 1
worker_class = "sync"
certfile = str(CERT)
keyfile = str(TLS_KEY)
forwarded_allow_ips = ""
secure_scheme_headers = {}
proxy_protocol = False
accesslog = None
errorlog = "-"
limit_request_line = 2048
limit_request_fields = 40
limit_request_field_size = 4096
timeout = 30

def ssl_context(conf, default_ssl_context_factory):
    from private_staff_pilot import _tls_context
    import os
    return _tls_context(CERT, TLS_KEY, os.environ["COURTMON_STAFF_TLS_CERT_SHA256"])
