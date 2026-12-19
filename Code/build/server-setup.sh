#!/usr/bin/env bash
# One-time server setup for Forex Insight downloads on the mustajabsolutions.com server.
# Serves /var/www/downloads at https://(www.)mustajabsolutions.com/download/
# Safe to run again: it only adds the nginx include once, keeps a backup of the
# site config and restores it if `nginx -t` fails.
#
#   scp -i key.pem server-setup.sh ubuntu@<server>:/tmp/ && ssh -i key.pem ubuntu@<server> 'bash /tmp/server-setup.sh'
set -euo pipefail

CONF=/etc/nginx/sites-available/mustajabsolutions.com
SNIPPET=/etc/nginx/snippets/forexinsight-downloads.conf

sudo mkdir -p /var/www/downloads
sudo chown ubuntu:ubuntu /var/www/downloads

sudo tee "$SNIPPET" >/dev/null <<'EOF'
# Forex Insight installer and update manifest (written by build/publish.ps1).
location = /download/latest.json {
    alias /var/www/downloads/latest.json;
    default_type application/json;
    add_header Cache-Control "no-cache, must-revalidate";
}
location /download/ {
    alias /var/www/downloads/;
    autoindex off;
    default_type application/octet-stream;
}
EOF

if grep -q "forexinsight-downloads.conf" "$CONF"; then
    echo "nginx include already present"
else
    BACKUP="/home/ubuntu/mustajabsolutions.com.nginx.bak-$(date +%Y%m%d%H%M%S)"
    sudo cp "$CONF" "$BACKUP"
    echo "backup: $BACKUP"
    # Only the first server block (the HTTPS one) gets the include.
    sudo sed -i '0,/server_name mustajabsolutions.com www.mustajabsolutions.com;/s//&\n    include snippets\/forexinsight-downloads.conf;/' "$CONF"
    if ! sudo nginx -t; then
        echo "nginx -t failed: restoring the backup"
        sudo cp "$BACKUP" "$CONF"
        exit 1
    fi
fi

sudo nginx -t
sudo systemctl reload nginx
echo "ok: /download/ is served from /var/www/downloads"
