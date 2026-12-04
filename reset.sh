#!/usr/bin/env bash
# Live 端侧 reset：清空对话/场次历史 + 重启 server.py
#
# 用法：
#   ./reset.sh              清历史 + 重启（开发阶段常用）
#   ./reset.sh --no-restart 只清历史，不重启
#
# 清掉的历史：
#   sessions/<id>/           全部历史场次（对话 / 字幕 / 总结）
#   sessions/.current.json / .counter   当前场次指针与编号
#   .private/memory.md       跨场记忆
#   .private/state.json      场次状态（重启后按默认值重建）
#
# 不碰的东西：.private/rtc.json（引擎凭据）、日志、录音调试文件。

set -euo pipefail
cd "$(dirname "$0")"

RESTART=1
case "${1:-}" in
  --no-restart) RESTART=0 ;;
  -h|--help)
    sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
    exit 0 ;;
esac

# 1. 停掉正在跑的 server.py（pid 文件可能过期，用 pkill 兜底）
if [ -f .private/server.pid ]; then
  PID=$(cat .private/server.pid 2>/dev/null || true)
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    echo "==> 停止 server.py (PID $PID)"
    kill "$PID" 2>/dev/null || true
    for _ in $(seq 1 40); do
      kill -0 "$PID" 2>/dev/null || break
      sleep 0.25
    done
  fi
  rm -f .private/server.pid
fi
pkill -f "server\.py" 2>/dev/null || true
sleep 1

# 2. 清空历史
echo "==> 清空历史场次与记忆"
rm -rf sessions/[0-9][0-9][0-9][0-9]
rm -f sessions/.current.json sessions/.counter
rm -f .private/memory.md
rm -f .private/state.json

# 3. 重启（与 launcher/main.swift 同一套环境变量，保证行为一致）
if [ "$RESTART" -eq 1 ]; then
  echo "==> 重启 server.py"
  PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin \
    LANG=en_US.UTF-8 PYTHONIOENCODING=utf-8 \
    nohup /usr/bin/python3 server.py >> .private/server.log 2>&1 &
  echo $! > .private/server.pid
  echo "✅ reset 完成，server.py 已重启 (PID $(cat .private/server.pid))"
else
  echo "✅ 历史已清空（未重启）"
fi
