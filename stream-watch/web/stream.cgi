#!/bin/sh
# StreamWatch panel CGI on N30 Pro.
# Same pattern as /www/cgi-bin/coc: the page is served by the router,
# and this CGI makes the HTTP request to the work computer.
# Token stays on the router and is never sent to the browser.

UP="http://100.127.202.63:18082"
TOKEN_FILE="/etc/n30_stream.token"
WORK="/mnt/usb/tmp/stream_cgi_$$"

if [ ! -d /mnt/usb/tmp ] || [ ! -w /mnt/usb/tmp ]; then
  printf "Content-Type: application/json; charset=utf-8\n"
  printf "Cache-Control: no-store, no-cache, must-revalidate\n\n"
  printf '{"ok":false,"error":"USB 临时目录不可用"}\n'
  exit 0
fi

mkdir -p "$WORK" 2>/dev/null || {
  printf "Content-Type: application/json; charset=utf-8\n"
  printf "Cache-Control: no-store, no-cache, must-revalidate\n\n"
  printf '{"ok":false,"error":"无法创建 CGI 工作目录"}\n'
  exit 0
}

cleanup() {
  rm -rf "/mnt/usb/tmp/stream_cgi_$$"
}
trap cleanup EXIT
trap 'cleanup; exit 129' HUP
trap 'cleanup; exit 130' INT
trap 'cleanup; exit 141' PIPE
trap 'cleanup; exit 143' TERM

# uhttpd sends SIGKILL to a CGI still running when the request is freed.
# Keep the response open and remove the work directory before sending anything.
prepare_response() {
  exec 3<"$OUT" || { cleanup; exit 1; }
  cleanup
}

ACTION=""
OID=""
LOGIN=""
LINES=""
PLATFORM=""
Q=""
case "$-" in
  *f*) INITIAL_NOGLOB=0 ;;
  *) INITIAL_NOGLOB=1; set -f ;;
esac
OLD_IFS="$IFS"
IFS='&'
for kv in $QUERY_STRING; do
  case "$kv" in
    action=*) ACTION="${kv#action=}" ;;
    oid=*) OID="${kv#oid=}" ;;
    login=*) LOGIN="${kv#login=}" ;;
    lines=*) LINES="${kv#lines=}" ;;
    platform=*) PLATFORM="${kv#platform=}" ;;
    q=*) Q="${kv#q=}" ;;
  esac
done
IFS="$OLD_IFS"
[ "$INITIAL_NOGLOB" = 0 ] || set +f

json_header() {
  printf "Content-Type: application/json; charset=utf-8\n"
  printf "Cache-Control: no-store, no-cache, must-revalidate\n\n"
}

fail() {
  cleanup
  json_header
  printf '{"ok":false,"error":"%s"}\n' "$1"
  exit 0
}

urldecode() {
  printf '%b' "$(printf '%s' "$1" | sed 's/+/ /g; s/%\([0-9A-Fa-f][0-9A-Fa-f]\)/\\x\1/g')"
}

[ -r "$TOKEN_FILE" ] || fail "控台令牌未配置"
TOKEN=$(tr -d '\n' < "$TOKEN_FILE")
[ -n "$TOKEN" ] || fail "控台令牌为空"

read_post_body() {
  LEN="${CONTENT_LENGTH:-0}"
  case "$LEN" in
    ''|*[!0-9]*) LEN=0 ;;
  esac
  if [ "$LEN" -gt 65536 ]; then
    fail "请求过大"
  fi
  if [ "$LEN" -gt 0 ]; then
    dd bs=1 count="$LEN" of="$WORK/in" 2>/dev/null
  else
    printf '{}' > "$WORK/in"
  fi
}

METHOD="${REQUEST_METHOD:-GET}"
HDR="$WORK/hdr"
OUT="$WORK/body"

proxy() {
  _method="$1"
  _path="$2"
  _data="$3"
  _maxtime="${4:-20}"
  CURL_RC=0
  if [ "$_method" = "POST" ]; then
    CODE=$(curl -sS -o "$OUT" -D "$HDR" -w "%{http_code}" --noproxy '*' \
      --connect-timeout 5 --max-time "$_maxtime" \
      -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
      --data-binary "$_data" "$UP$_path" 2>"$WORK/err")
    CURL_RC=$?
  elif [ "$_method" = "DELETE" ]; then
    CODE=$(curl -sS -o "$OUT" -D "$HDR" -w "%{http_code}" --noproxy '*' \
      --connect-timeout 5 --max-time "$_maxtime" \
      -X DELETE -H "Authorization: Bearer $TOKEN" \
      "$UP$_path" 2>"$WORK/err")
    CURL_RC=$?
  else
    CODE=$(curl -sS -o "$OUT" -D "$HDR" -w "%{http_code}" --noproxy '*' \
      --connect-timeout 5 --max-time "$_maxtime" \
      -H "Authorization: Bearer $TOKEN" "$UP$_path" 2>"$WORK/err")
    CURL_RC=$?
  fi
  [ -n "$CODE" ] || CODE=000
  [ "$CURL_RC" -eq 0 ] || CODE=000
}

safe_oid() {
  _v="$1"
  [ -n "$_v" ] || return 1
  [ "${#_v}" -le 128 ] || return 1
  case "$_v" in
    *[!A-Za-z0-9_-]*) return 1 ;;
  esac
  return 0
}

safe_login() {
  _v="$1"
  [ -n "$_v" ] || return 1
  [ "${#_v}" -le 64 ] || return 1
  case "$_v" in
    *[!A-Za-z0-9_]*) return 1 ;;
  esac
  return 0
}

case "$ACTION" in
  status)
    [ "$METHOD" = "GET" ] || fail "方法不允许"
    proxy GET "/api/status"
    ;;
  live)
    [ "$METHOD" = "GET" ] || fail "方法不允许"
    proxy GET "/api/live"
    ;;
  watchlist)
    [ "$METHOD" = "GET" ] || fail "方法不允许"
    proxy GET "/api/watchlist"
    ;;
  resolve)
    [ "$METHOD" = "GET" ] || fail "方法不允许"
    case "$PLATFORM" in
      rplay|twitch) ;;
      *) fail "平台无效" ;;
    esac
    Q=$(urldecode "$Q")
    [ -n "$Q" ] || fail "请填写主播链接或 ID"
    [ "${#Q}" -le 2048 ] || fail "输入过长"
    CURL_RC=0
    CODE=$(curl -sS -o "$OUT" -D "$HDR" -w "%{http_code}" --noproxy '*' \
      --connect-timeout 5 --max-time 20 \
      -G -H "Authorization: Bearer $TOKEN" \
      --data-urlencode "platform=$PLATFORM" \
      --data-urlencode "q=$Q" \
      "$UP/api/resolve" 2>"$WORK/err")
    CURL_RC=$?
    [ -n "$CODE" ] || CODE=000
    [ "$CURL_RC" -eq 0 ] || CODE=000
    ;;
  notified)
    [ "$METHOD" = "GET" ] || fail "方法不允许"
    proxy GET "/api/notified"
    ;;
  logs)
    [ "$METHOD" = "GET" ] || fail "方法不允许"
    if [ -z "$LINES" ]; then
      LINES=100
    fi
    case "$LINES" in
      ''|*[!0-9]*) fail "日志条数无效" ;;
    esac
    [ "${#LINES}" -le 3 ] || fail "日志条数无效"
    { [ "$LINES" -ge 1 ] && [ "$LINES" -le 500 ]; } || fail "日志条数无效"
    proxy GET "/api/logs?lines=$LINES"
    ;;
  watchlist-rplay)
    [ "$METHOD" = "POST" ] || fail "方法不允许"
    read_post_body
    proxy POST "/api/watchlist/rplay" "@$WORK/in"
    ;;
  watchlist-twitch)
    [ "$METHOD" = "POST" ] || fail "方法不允许"
    read_post_body
    proxy POST "/api/watchlist/twitch" "@$WORK/in"
    ;;
  watchlist-rplay-del)
    case "$METHOD" in
      POST|DELETE) ;;
      *) fail "方法不允许" ;;
    esac
    OID=$(urldecode "$OID")
    safe_oid "$OID" || fail "oid 无效"
    proxy DELETE "/api/watchlist/rplay/$OID"
    ;;
  watchlist-twitch-del)
    case "$METHOD" in
      POST|DELETE) ;;
      *) fail "方法不允许" ;;
    esac
    LOGIN=$(urldecode "$LOGIN")
    LOGIN=$(printf '%s' "$LOGIN" | tr 'A-Z' 'a-z')
    safe_login "$LOGIN" || fail "login 无效"
    proxy DELETE "/api/watchlist/twitch/$LOGIN"
    ;;
  notified-clear)
    [ "$METHOD" = "POST" ] || fail "方法不允许"
    printf '{}' > "$WORK/in"
    proxy POST "/api/notified/clear" "@$WORK/in"
    ;;
  check-once)
    [ "$METHOD" = "POST" ] || fail "方法不允许"
    printf '{}' > "$WORK/in"
    proxy POST "/api/check-once" "@$WORK/in" 110
    ;;
  *)
    fail "invalid action"
    ;;
esac

if [ "$CODE" = "000" ]; then
  cleanup
  printf "Status: 502 Bad Gateway\n"
  json_header
  printf '{"ok":false,"error":"工作电脑上的开播监控接口连不上"}\n'
  exit 0
fi

if [ ! -s "$OUT" ]; then
  printf '{"ok":false,"error":"empty response"}\n' > "$OUT"
fi
prepare_response
case "$CODE" in
  200) ;;
  201) printf "Status: 201 Created\n" ;;
  202) printf "Status: 202 Accepted\n" ;;
  2??) printf "Status: %s Upstream Response\n" "$CODE" ;;
  *)
    case "$CODE" in
      400) REASON="Bad Request" ;;
      401) REASON="Unauthorized" ;;
      403) REASON="Forbidden" ;;
      404) REASON="Not Found" ;;
      405) REASON="Method Not Allowed" ;;
      408) REASON="Request Timeout" ;;
      409) REASON="Conflict" ;;
      413) REASON="Payload Too Large" ;;
      422) REASON="Unprocessable Entity" ;;
      429) REASON="Too Many Requests" ;;
      500) REASON="Internal Server Error" ;;
      501) REASON="Not Implemented" ;;
      502) REASON="Bad Gateway" ;;
      503) REASON="Service Unavailable" ;;
      504) REASON="Gateway Timeout" ;;
      *) REASON="Upstream Response" ;;
    esac
    printf "Status: %s %s\n" "$CODE" "$REASON"
    ;;
esac
json_header
cat <&3
exec 3<&-
exit 0
