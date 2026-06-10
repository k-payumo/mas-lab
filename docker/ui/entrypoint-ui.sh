#!/bin/sh
set -eu

API_URL="${VITE_API_BASE_URL:-${VITE_API_URL:-http://localhost:8090}}"

cat > /usr/share/nginx/html/env-config.js <<EOF
window.__MAS_LAB_API_BASE_URL__ = "${API_URL}";
EOF

exec nginx -g "daemon off;"
