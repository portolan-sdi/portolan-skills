#!/usr/bin/env bash
# Probe one upstream asset for the capabilities a metadata-only
# mirror depends on: ranged GET, HEAD size, and CORS preflight.
# A failed probe limits clients. It does not make the catalog
# non-conformant (PORTO-CORE-073). Usage:
#   probe-upstream.sh <ASSET_URL> [ORIGIN]
#
# Prints PASS or FAIL for each capability, with the header that decided it.
# Exit 0 when all pass, 1 when any fails, 2 when the file could not be read.
set -uo pipefail

ASSET_URL="${1:?usage: probe-upstream.sh <ASSET_URL> [ORIGIN]}"
ORIGIN="${2:-https://example.org}"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT
REQUEST_HEADERS="Range If-Match If-Modified-Since If-None-Match If-Unmodified-Since"
EXPOSED_HEADERS="Content-Range Accept-Ranges ETag"
FAILED=0

# A redirect from https to http is an error. A browser refuses it too.
CURL=(curl -sS --max-time 60)
case "$ASSET_URL" in https://*) CURL+=(--proto-redir '=https') ;; esac

# header FILE NAME: the value of NAME in the last response saved in FILE.
header() {
  tr -d '\r' < "$1" | awk -v name="$2" '
    /^HTTP\// { value = "" }
    { split($0, part, ":"); if (tolower(part[1]) == tolower(name)) { value = substr($0, length(part[1]) + 2); sub(/^[ \t]+/, "", value) } }
    END { print value }'
}

# missing LIST NAME...: the names that a comma-separated header value lacks.
missing() {
  local list=",${1//[[:space:]]/}," name; shift
  [ "$list" = ",*," ] && return
  for name in "$@"; do
    grep -qiF ",$name," <<< "$list" || printf '%s ' "$name"
  done
}

report() { # report <0 when the check passed> <name> <evidence>
  if [ "$1" -eq 0 ]; then echo "PASS $2: $3"; else echo "FAIL $2: $3"; FAILED=1; fi
}

allows_origin() { [ "$1" = "*" ] || [ "$1" = "$ORIGIN" ]; }

if ! read -r STATUS FINAL_URL < <("${CURL[@]}" -L -D "$OUT/get" -o "$OUT/body" \
    -H 'Range: bytes=0-16383' -H "Origin: $ORIGIN" \
    -w '%{http_code} %{url_effective}\n' "$ASSET_URL"); then
  echo "Could not read $ASSET_URL" >&2; exit 2
fi
case "$STATUS" in
  2??) ;;
  *) echo "Could not read $ASSET_URL: status $STATUS" >&2; exit 2 ;;
esac
[ "$FINAL_URL" = "$ASSET_URL" ] || echo "Redirected to $FINAL_URL"

RANGE="$(header "$OUT/get" Content-Range)"
[ "$STATUS" = 206 ] && [[ "$RANGE" == "bytes 0-"* ]]
report $? range "status $STATUS, Content-Range: ${RANGE:-none}, $(wc -c < "$OUT/body" | tr -d ' ') bytes received"

VALUE="$(header "$OUT/get" Accept-Ranges)"
[ "$VALUE" = bytes ]
report $? accept-ranges "Accept-Ranges: ${VALUE:-none}"

"${CURL[@]}" -I -H "Origin: $ORIGIN" "$FINAL_URL" > "$OUT/head"
VALUE="$(header "$OUT/head" Content-Length)"
TOTAL="${RANGE##*/}"
[ -n "$VALUE" ] && { [ -z "$TOTAL" ] || [ "$TOTAL" = "*" ] || [ "$TOTAL" = "$VALUE" ]; }
report $? head-size "HEAD Content-Length: ${VALUE:-none}, Content-Range total: ${TOTAL:-none}"

VALUE="$(header "$OUT/get" Access-Control-Allow-Origin)"
allows_origin "$VALUE"
report $? cors-read "GET Access-Control-Allow-Origin: ${VALUE:-none}"

VALUE="$(header "$OUT/get" Access-Control-Expose-Headers)"
# shellcheck disable=SC2086
LACKS="$(missing "$VALUE" $EXPOSED_HEADERS)"
[ -z "$LACKS" ]
report $? cors-expose "Access-Control-Expose-Headers: ${VALUE:-none}${LACKS:+, missing ${LACKS% }}"

PREFLIGHT="$("${CURL[@]}" -D "$OUT/options" -o /dev/null -w '%{http_code}' -X OPTIONS \
  -H "Origin: $ORIGIN" \
  -H 'Access-Control-Request-Method: GET' \
  -H "Access-Control-Request-Headers: ${REQUEST_HEADERS// /,}" \
  "$FINAL_URL")"
VALUE="$(header "$OUT/options" Access-Control-Allow-Headers)"
# shellcheck disable=SC2086
LACKS="$(missing "$VALUE" $REQUEST_HEADERS)"
[[ "$PREFLIGHT" == 2?? ]] && allows_origin "$(header "$OUT/options" Access-Control-Allow-Origin)" && [ -z "$LACKS" ]
report $? cors-preflight "status $PREFLIGHT, Access-Control-Allow-Headers: ${VALUE:-none}${LACKS:+, missing ${LACKS% }}"

exit "$FAILED"
