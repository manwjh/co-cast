# -*- coding: utf-8 -*-
"""MCP 定义面：内层世界的「作者世界」——AI 即兴写一个世界，摆到台上。

和 motion_tools 的分工一样：这里只有数据（name / description / inputSchema）
和一次调用的合法性检查，真正的 IO 在 mcp/motion_server.py（POST /__holo/world）。
校验口径与 app/holo_worlds.py 保持一致——那边的 PARAMS / PALETTE 表是唯一真源，
schema 描述由它拼出来，别在这里另抄一份范围。

作者语言（AI 写什么）：
  kind=city   → 天际线：pitch/street（街区与街道）、minHeight/maxHeight、
                lowRise（大屏方向的限高扇区）、downtown（楼高偏置点）、seed
  kind=desert → 沙丘：maxHeight、windAngle（风向弧度）、wavelength（沙丘间距）、
                mesas（平顶山）、seed
  kind=glb    → 模型：params.url（/models/ 下的 .glb）、place（center/left/right 默认落点）、
                clips（要播的片段名）、maxHeight（贴合高度上限）、scale（0.3–2 整体倍率）、
                x/z（世界坐标，米，±10）、lift（离地高度 0–4 米）、yaw（绕竖轴旋转 −180–180 度）
  palette     → city: base/edge/window；desert: base/edge/sun；glb: edge（#rrggbb）
"""

from __future__ import annotations

from app import holo_worlds

ACTIONS = ("list", "create", "update", "delete", "apply")

_CITY_DOC = (
    "程序化天际线。params 可选：radius 4–11.4、pitch 0.8–4、street 0.2–1.2、"
    "minHeight 0.1–3、maxHeight 0.5–6、lowRise{halfAngle 0–1.4, maxHeight 0.1–2}、"
    "downtown[{x,z,reach}，最多 4 个]、seed 0–2^31。"
)
_DESERT_DOC = (
    "程序化沙丘。params 可选：radius 4–11.4、maxHeight 0.2–3、windAngle −3.15–3.15（弧度）、"
    "wavelength 1–8、mesas[{x,z,radius,height}，最多 6 个]、lowRise{halfAngle, maxHeight}、seed 0–2^31。"
)

TOOLS = [
    {
        "name": "holo_world",
        "description": (
            "内层世界（圆圈里那层全息影像）：写一个、改一个、删一个、摆到台上。"
            "整场内只有一个世界库，没有内置世界也没有系统预置；删了就是没有。"
            "create 让 AI 即兴写规格 → 落盘 →（apply:true 时）立刻换成这个场景。"
            "list 看库里现有的世界。id 形如 world:<slug>；kind 建好之后不能改（换引擎等于换一个世界）。"
            "params 里刻意不收 clear（站位与镜头走廊的清空区由几何算，AI 写了会把数字人埋起来）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": list(ACTIONS),
                    "description": (
                        "list 只读；create 新建（要 world）；update 改（要 id + patch，或 id + world 整体覆盖）；"
                        "delete 从世界库里删掉（要 id；引用它的预设会自动回落成关闭）；"
                        "apply 摆到台上（要 id；传 null 或省略 = 关掉内层世界）。"
                    ),
                },
                "id": {
                    "type": "string",
                    "pattern": "^world:[A-Za-z0-9_-]{1,48}$",
                    "description": "世界 id，形如 world:neon-rain（库里所有世界都长这样）。",
                },
                "world": {
                    "type": "object",
                    "description": "create 的世界规格：{name, hint, kind, params, palette}。",
                    "properties": {
                        "name": {"type": "string", "description": "世界名，≤24 字。"},
                        "hint": {"type": "string", "description": "一句话说明，≤40 字。"},
                        "kind": {
                            "type": "string",
                            "enum": ["city", "desert", "glb"],
                            "description": (
                                "city = " + _CITY_DOC + " desert = " + _DESERT_DOC
                                + " glb = 模型：params.url 是 /models/ 下的 .glb，"
                                  "place 可选 center/left/right，clips 是要播的片段名，"
                                  "maxHeight 0.5–12（贴合高度上限）、scale 0.3–2（整体倍率，"
                                  "缩小/放大就改它，1 = 贴合后的原大小）、"
                                  "x/z 世界坐标（米，±10，不写就用 place 的默认落点）、"
                                  "lift 离地高度（0–4 米）、yaw 绕竖轴旋转（−180–180 度）、"
                                  "palette.edge 是轮廓色。"
                            ),
                        },
                        "params": {
                            "type": "object",
                            "description": "按 kind 选参数（未写的用默认值）。" + _CITY_DOC + " " + _DESERT_DOC,
                        },
                        "palette": {
                            "type": "object",
                            "description": (
                                "配色，#rrggbb。city 认 base / edge / window；"
                                "desert 认 base / edge / sun。"
                            ),
                            "properties": {
                                "base": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
                                "edge": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
                                "window": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
                                "sun": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
                            },
                        },
                    },
                    "required": ["name", "kind"],
                },
                "patch": {
                    "type": "object",
                    "description": "update 的增量：name / hint / params / palette 里给哪几项改哪几项。",
                },
                "apply": {
                    "type": "boolean",
                    "description": "create / update 之后立刻摆到台上（改的是在用预设的 holo；直播中也放行）。",
                },
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
]


def list_tools() -> list[dict]:
    import copy
    return copy.deepcopy(TOOLS)


def call_tool(name: str, arguments: dict | None) -> dict:
    """校验一次调用，返回 {"ok", "method", "path", "body", "error"}。

    method/path 交给 mcp/motion_server.py 去发请求；这里不碰 IO，也不抛异常——
    MCP 客户端应该拿到可读的中文错误，而不是 500 或栈。
    """
    if name != "holo_world":
        return {"ok": False, "error": "未知工具：%s" % name}
    args = arguments if isinstance(arguments, dict) else {}
    action = str(args.get("action") or "").strip()
    if action not in ACTIONS:
        return {"ok": False, "error": "action 只能是：%s" % " / ".join(ACTIONS)}

    if action == "list":
        return {"ok": True, "method": "GET", "path": "/__holo/worlds", "body": None}

    if action == "create":
        world = args.get("world")
        if not isinstance(world, dict):
            return {"ok": False, "error": "create 要传 world（{name, kind, params, palette}）"}
        try:
            holo_worlds.clean_world(world)   # 先在这里挑一遍毛病，别等 HTTP 400
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "method": "POST", "path": "/__holo/world",
                "body": {"action": "create", "world": world, "apply": bool(args.get("apply"))}}

    if action == "update":
        wid = str(args.get("id") or "").strip()
        if not holo_worlds.is_world_id(wid):
            return {"ok": False, "error": "update 要传 id（world:<slug>）"}
        patch = args.get("patch")
        if patch is None and isinstance(args.get("world"), dict):
            patch = args["world"]
        if not isinstance(patch, dict) or not patch:
            return {"ok": False, "error": "update 要传 patch（至少改一项）"}
        return {"ok": True, "method": "POST", "path": "/__holo/world",
                "body": {"action": "update", "id": wid, "patch": patch,
                         "apply": bool(args.get("apply"))}}

    if action == "delete":
        wid = str(args.get("id") or "").strip()
        if not holo_worlds.is_world_id(wid):
            return {"ok": False, "error": "delete 要传 id（world:<slug>）"}
        return {"ok": True, "method": "POST", "path": "/__holo/world",
                "body": {"action": "delete", "id": wid}}

    # apply：id 省略 / null = 关掉内层世界
    raw = args.get("id")
    wid = None if raw in (None, "") else str(raw).strip()
    if wid is not None and not holo_worlds.is_world_id(wid):
        return {"ok": False, "error": "apply 的 id 要形如 world:<slug>，或传 null 关闭"}
    return {"ok": True, "method": "POST", "path": "/__holo/world",
            "body": {"action": "apply", "id": wid}}
