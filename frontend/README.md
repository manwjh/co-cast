# 前端（Vue 3 + TypeScript + Vite）

三个页面共用一个后端（`server.py`，默认 `127.0.0.1:8765`）：

| 页面 | 入口 | 构建产物 |
| --- | --- | --- |
| 演播室（3D 舞台） | `studio.html` → `src/main.studio.ts` | `dist/studio.html` |
| 控制台（导演台） | `console.html` → `src/main.console.ts` | `dist/console.html` |
| 观测台 | `observe.html` → `src/main.observe.ts` | `dist/observe.html` |

后端直接托管 `dist/` 静态产物，所以改完前端必须重新构建才能被 `http://localhost:8765/studio` 看到。

## 命令

```bash
npm install
npm run dev        # Vite 开发服务器 :5173，代理 /ws、/__、/media、/static 到 :8765
npm run build      # vue-tsc 类型检查 + 构建到 dist/（后端托管的就是这份）
npm run test:client  # tsc 编译纯逻辑模块 + 跑 tests/ 下的 .cjs 单测
```

开发时直接开 `http://localhost:5173/studio.html`（仓库没有 `index.html`，根路径 `/` 会 404）。

## 目录

- `src/lib/` — 3D 舞台与纯逻辑模块（`studio-scene` 场景、`studio-avatar` 演员、`anim/` 动画层栈、`voice-client` 语音通道）
- `src/views/` — 三个页面组件（`studio/`、`console/`、`observe/`）
- `src/composables/` — `useVoice` 等组合式状态
- `src/styles/` — 全局样式（注意：`studio.css` 是演播室专用的全局样式文件）

几何尺寸的唯一真源见仓库根目录 `shared/capabilities.json`（与 `src/lib/studio-capabilities.ts` 由 `tests/test_geometry_contract.py` 强制对齐）。
