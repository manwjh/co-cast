#!/usr/bin/env bash
# 直播窗口外的「手动门禁」：三条浏览器/真网关测试，CI 跑不了。
#
#   bash tools/manual_gates.sh
#
# 全部在沙盒端口 + 临时目录里跑，**绝不碰 8765 上正在播的那一场**
# （舞台页会抢 leader，等于把观众的流踢掉）。
# 退出码：全部通过为 0。
set -uo pipefail
cd "$(dirname "$0")/.."

PORT="${LIVE_MANUAL_PORT:-8786}"
CDP="${LIVE_MANUAL_CDP:-9793}"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/live-manual-XXXX")"
SRV=""
FAIL=0

cleanup() {
    if [ -n "$SRV" ]; then
        kill "$SRV" 2>/dev/null
        wait "$SRV" 2>/dev/null
    fi
    rm -rf "$TMP"
}
trap cleanup EXIT

export LIVE_STAGE_PORT="$PORT"
export LIVE_STATE_FILE="$TMP/state.json"
export LIVE_SESSIONS_DIR="$TMP/sessions"
export LIVE_ECHO=0
export VOICE_ENGINE="xknot://ws://127.0.0.1:1/v1/tools/rtc?token=x"

python3 server.py >"$TMP/srv.log" 2>&1 &
SRV=$!
python3 - "$PORT" <<'PY'
import socket, sys, time
port = int(sys.argv[1])
for _ in range(80):
    try:
        socket.create_connection(("127.0.0.1", port), 0.3).close()
        raise SystemExit(0)
    except OSError:
        time.sleep(0.25)
raise SystemExit("沙盒服务没起来")
PY
[ $? -ne 0 ] && { echo "✗ 沙盒服务没起来"; exit 2; }

python3 live.py start "手动门禁" "sandbox" >/dev/null 2>&1

run() {
    local name="$1"; shift
    echo "== $name =="
    if "$@"; then
        echo "✓ $name"
    else
        echo "✗ $name"
        FAIL=1
    fi
}

run "UI 渲染（舞台页）" env LIVE_UI_CDP_PORT="$CDP" LIVE_STAGE_PORT="$PORT" python3 tests/test_ui.py
run "控制台按钮" env LIVE_TEST_WRITE=1 LIVE_STAGE="http://127.0.0.1:$PORT" python3 tests/test_console.py
run "浏览器上行（假麦克风）" python3 tests/test_browser_audio.py

[ "$FAIL" -eq 0 ] && echo "手动门禁全过" || echo "手动门禁有失败"
exit "$FAIL"
