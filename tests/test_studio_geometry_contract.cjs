/**
 * 跨前后端「几何契约」一致性测试。
 *
 * 演播室的基础几何（大屏尺寸、站位、视线目标、机位配对）在两端各有一份实现：
 *   - 前端 `frontend/src/lib/studio-capabilities.ts`（编译成 CommonJS 后在此 require）
 *   - 后端 `app/turn/capabilities.py`（动作导演 DSH 的可执行契约）
 *
 * 两份都从同一组基础参数（ROOM_RADIUS / SCREEN_SCALE / …）用同一套公式推导，
 * 但靠注释「保持一致」容易漂移——历史上就出过站位半径用错、真人交流位算错的 bug。
 *
 * 本测试把两端算出的几何各导出一份，逐字段断言相等（浮点用 1e-6 容差），
 * 谁改了参数没同步，CI 立刻报错。
 *
 * 跑法：先 `cd frontend && npx tsc -p tsconfig.client.json`，再
 * `node tests/test_studio_geometry_contract.cjs`（CI 由 `npm run test:client` 串起来）。
 */

const { spawnSync } = require('child_process')
const path = require('path')

const ROOT = path.resolve(__dirname, '..')
const FE = require(path.join(ROOT, '.vc-test', 'lib', 'studio-capabilities.js'))

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) {
    pass++
    console.log('  ✓ ' + name)
  } else {
    fail++
    console.log('  ✗ ' + name + '  ' + (detail || ''))
  }
}

// 后端导出同一套几何（用内联脚本读 capabilities.py，输出 JSON 供这里对比）。
const PY = `
import json
import app.turn.capabilities as c
p = c.CAPABILITIES["positions"]
t = c.CAPABILITIES["targets"]
def xyz(d):
    return {k: d[k] for k in ("x", "y", "z")}
out = {
    "room_radius": c.ROOM_RADIUS,
    "screen": {
        "scale": c.SCREEN_SCALE,
        "center_y": c.SCREEN_CENTER_Y,
        "zone_height": c.SCREEN_ZONE_HEIGHT,
        "zone_gap": c.SCREEN_ZONE_GAP,
        "wall_radius": c.SCREEN_WALL_RADIUS,
        "wall_span": c._SCREEN_WALL_SPAN,
    },
    "positions": {"host": xyz(p["host"]), "human": xyz(p["human"])},
    "station_shots": {"host": p["host"]["shot"], "human": p["human"]["shot"]},
    "targets": {
        "audience": xyz(t["audience"]),
        "camera": xyz(t["camera"]),
        "human": xyz(t["human"]),
        "content": xyz(t["content"]),
    },
    "lane": {
        "radius": c.ARC_LANE_RADIUS,
        "s_limit": c.ARC_S_LIMIT,
        "focus_standoff": c.FOCUS_STANDOFF,
        "center": xyz(c.CAPABILITIES["places"]["center"]),
        "points": {("%g" % s): c.arc_lane_point(s) for s in (0, 5.26, -10.5, 25.98)},
        "approach": c.focus_approach({"x": t["content"]["x"], "y": t["content"]["y"], "z": t["content"]["z"]}),
    },
}
print(json.dumps(out))
`

const run = spawnSync('python3', ['-c', PY], { cwd: ROOT, encoding: 'utf8' })
if (run.status !== 0) {
  console.error('后端几何导出失败：')
  console.error(run.stderr)
  process.exit(1)
}

let backend
try {
  backend = JSON.parse(run.stdout)
} catch (e) {
  console.error('后端几何输出不是合法 JSON：' + run.stdout)
  process.exit(1)
}

const EPS = 1e-6
const close = (a, b) => Math.abs(a - b) <= EPS

function vec3(name, fe, be) {
  check(`${name}.x`, close(fe.x, be.x), `fe=${fe.x} be=${be.x}`)
  check(`${name}.y`, close(fe.y, be.y), `fe=${fe.y} be=${be.y}`)
  check(`${name}.z`, close(fe.z, be.z), `fe=${fe.z} be=${be.z}`)
}

console.log('前后端几何契约一致性')

// 1 基础标量
check('room_radius', FE.ROOM_RADIUS === backend.room_radius, `${FE.ROOM_RADIUS} vs ${backend.room_radius}`)
check('screen.scale', close(FE.SCREEN_SCALE, backend.screen.scale), `${FE.SCREEN_SCALE} vs ${backend.screen.scale}`)
check('screen.center_y', close(FE.SCREEN_CENTER_Y, backend.screen.center_y))
check('screen.zone_height', close(FE.SCREEN_ZONE_HEIGHT, backend.screen.zone_height), `${FE.SCREEN_ZONE_HEIGHT} vs ${backend.screen.zone_height}`)
check('screen.zone_gap', close(FE.SCREEN_ZONE_GAP, backend.screen.zone_gap))
check('screen.wall_radius', close(FE.SCREEN_WALL_RADIUS, backend.screen.wall_radius))
check('screen.wall_span', close(FE.SCREEN_WALL_SPAN, backend.screen.wall_span), `${FE.SCREEN_WALL_SPAN} vs ${backend.screen.wall_span}`)

// 2 站位
vec3('positions.host', FE.POSITIONS.host, backend.positions.host)
vec3('positions.human', FE.POSITIONS.human, backend.positions.human)

// 3 站位 → 配对机位
check('station_shots.host', JSON.stringify(FE.STATION_SHOTS.host) === JSON.stringify(backend.station_shots.host),
  `${JSON.stringify(FE.STATION_SHOTS.host)} vs ${JSON.stringify(backend.station_shots.host)}`)
check('station_shots.human', JSON.stringify(FE.STATION_SHOTS.human) === JSON.stringify(backend.station_shots.human),
  `${JSON.stringify(FE.STATION_SHOTS.human)} vs ${JSON.stringify(backend.station_shots.human)}`)

// 4 视线目标（human=左区中心，content=中区中心）
vec3('targets.audience', FE.TARGETS.audience, backend.targets.audience)
vec3('targets.camera', FE.TARGETS.camera, backend.targets.camera)
vec3('targets.human', FE.TARGETS.human, backend.targets.human)
vec3('targets.content', FE.TARGETS.content, backend.targets.content)

// 5 沿墙走道（新的位置模型）
check('lane.radius', close(FE.ARC_LANE_RADIUS, backend.lane.radius), `${FE.ARC_LANE_RADIUS} vs ${backend.lane.radius}`)
check('lane.s_limit', close(FE.ARC_S_LIMIT, backend.lane.s_limit), `${FE.ARC_S_LIMIT} vs ${backend.lane.s_limit}`)
check('lane.focus_standoff', close(FE.FOCUS_STANDOFF, backend.lane.focus_standoff))
vec3('lane.center', FE.CENTER, backend.lane.center)
for (const [s, point] of Object.entries(backend.lane.points)) {
  vec3(`lane.point(${s})`, FE.arcPoint(Number(s)), point)
}
vec3('lane.approach(content)', FE.focusApproach(FE.TARGETS.content), backend.lane.approach)

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
