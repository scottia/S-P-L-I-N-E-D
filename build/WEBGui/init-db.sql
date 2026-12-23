\getenv app_password SPLINED_PASSWORD
CREATE ROLE splined_v4 LOGIN PASSWORD :'app_password';
CREATE DATABASE splined_v4 OWNER splined_v4;
\! printf '%s' "$SPLINED_MARKER" > "$PGDATA/.splined-v4"
