# CourtMonitor: www HTTPS canonical redirect — 27.12.2026

Archive/reference only. This document records the approved and observed production
change; it is not an executable deployment plan. No private key, credential, or
private account data is included. The key pathname below is a configuration
reference only. Do not copy or read the key.

Separate www server blocks, as provided by the deployment owner:

```nginx
server {
    listen 80;
    server_name www.courtmonitor.ru;

    location ^~ /.well-known/acme-challenge/ {
        root /var/lib/letsencrypt;
        default_type text/plain;
        try_files $uri =404;
    }

    location / {
        return 308 https://courtmonitor.ru$request_uri;
    }
}

server {
    listen 443 ssl;
    server_name www.courtmonitor.ru;
    ssl_certificate /etc/letsencrypt/live/courtmonitor-www/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/courtmonitor-www/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    add_header Strict-Transport-Security "max-age=31536000" always;
    return 308 https://courtmonitor.ru$request_uri;
}
```

## Observed deployment verification (reported by the deploying agent)

- Separate www certificate issued; expiry 27 March 2027.
- External HTTPS request to www returned 308 to the apex; apex returned 200.
- External request to closed /account still returned 403.
- Existing apex configuration and certificate unchanged.
- Certbot webroot renewal timer active.
- No Sota Connect / iPhone route acceptance result: global availability from
  every network is not guaranteed. Recheck the affected path independently.

The main site's access controls, credentials, application code and public content
are outside this change. This record was archived from the verified report;
the archive operation itself did not access or modify the live server.
