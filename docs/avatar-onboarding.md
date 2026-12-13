# 数字人形象接入规范

> 状态：**规范（2026-12）**。这份文档回答一个问题：**一个新 GLB 怎么才算「能上台」**。
> 原则一句话：**统一补在入库前，不打运行时补丁**。契约不满足的模型不挂台，满足但不完全对齐的降级为 `adapted`。

---

## 1. 为什么要有这道门禁

程序化姿态、IK、语义动作全部**按骨骼名**找节点，表情**按 morph 名**找通道，走路标定**按髋骨世界高度**换算步幅。名字/单位对不上时 three 不报错，只会表现为「骨骼不动」「嘴不动」「走路没起伏」——线上看起来像动画坏了，其实是模型不合格。所以宁可加载时拒收并给出明确原因，也不要一个人站桩。

当前模型库共 5 个来源 119 个模型：

| 来源 | 根节点 | 髋高（米制） | 分级 |
|---|---|---|---|
| RPM（brunette / brunette-t） | `Armature` | 1.037 m | `native` |
| MakeHuman（mpfb） | `Armature` | 0.971 m | `native` |
| Avaturn | `Armature` | 1.010 m | `native` |
| MetaPerson（avatarsdk） | `Armature` | 0.934 m | `native` |
| Rocketbox × 110 | `rocketbox` → `0.01` 缩放 → `Bip01` | 成人 ≈ 0.92 m（儿童已移除） | `adapted` |

---

## 2. 统一契约（加载期硬门禁）

加载器在 `studio-avatar.ts` 挂台前用 `avatar-contract.ts` 的 `checkAvatarParts` 校验，不合格直接抛错拒收。**必选项只有两条**，其余是「对齐程度」问题（见 §3 分级）。

### 2.1 骨骼（20 根，`REQUIRED_BONES`）

```
Hips, Spine, Spine1, Spine2, Neck, Head,
LeftShoulder, LeftArm, LeftForeArm, LeftHand,
RightShoulder, RightArm, RightForeArm, RightHand,
LeftUpLeg, LeftLeg, LeftFoot,
RightUpLeg, RightLeg, RightFoot
```

站姿、走路、转身、IK 落脚、语义动作都靠这 20 根。换异骨架的模型要重跑 `frontend/scripts/bake_ual_clips.py`，否则 UAL 片段绑不上。

### 2.2 表情（9 个必选，`REQUIRED_MORPHS`）

```
eyeBlinkLeft, eyeBlinkRight,
viseme_aa, viseme_E, viseme_O, viseme_U,
mouthSmileLeft, mouthSmileRight,
browInnerUp
```

缺一组就是一帧不会动的脸。可选集（挑眉、眯眼、视线、下巴等）见 `rocketbox` 转换表的 `MORPHS` 白名单。

---

## 3. 分级：native / adapted / experimental

契约（2.1 / 2.2）通过之后，再按「统一到什么程度」分三档，导演台默认只展示前两档。

| 档 | 判定 | 含义 | 示例 |
|---|---|---|---|
| `native` | 骨架/朝向/髋骨/表情全部对齐 RPM 约定 | 动画零换算直接复用 | 5 个 RPM 系模型 |
| `adapted` | 契约通过，但 rest 朝向或髋骨单位没对齐 | 靠运行时换算救场，极端动作不自然 | Rocketbox × 114 |
| `experimental` | 契约不全或未验证 | 默认不展示；契约校验会拒收，不会真上台 | （预留） |

`AvatarModelOption` 上的 `capabilities` 字段声明三件事：

- `restAligned`：rest 朝向是否与 RPM/Mixamo 一致。Rocketbox 只改了骨名没重烘 bind pose，此值为 `false`。
- `metricHips`：髋骨局部位置是否米制非零。Rocketbox 的 `Hips` 局部为 `(0,0,0)`（位移在父节点 `Bip01` 上），此值为 `false`。
- `faceRigged`：9 个必选表情是否齐全（契约已强制，此字段是展示用）。

---

## 4. 入库前要统一什么（给流水线的清单）

新模型想进 `native` 档，转换流水线必须产出以下结果，而不是留给运行时打补丁：

1. **统一根节点名**：骨架根一律叫 `Armature`（对齐 RPM）。Rocketbox 现在叫 `rocketbox`，是 `adapted` 的原因之一。
2. **Hips 局部位置非零且米制**：髋骨高度写在 `Hips` 的局部 `translation` 上（单位米），父链不得带缩放。Rocketbox 的 0.01 缩放节点 + `Bip01` 位移要烘焙掉。
3. **身高归一到固定档位**：运行时已做**等比整体缩放**，把所有模型的 `Head` 骨世界 Y 统一到 `AVATAR_TARGET_HEAD_Y`（1.6 m）——换任意模型头顶/眼高一致（见 §5）。儿童形象已从系统移除，不再需要成人/儿童分档。
4. **rest 朝向重定向**：把 bind pose 转到与 Mixamo 同向并重烘蒙皮。只改骨名不重定向，就要靠 `anim/clipcal.ts` 的片段标定救场，大幅摆臂/舞蹈会不自然。
5. **材质角色统一命名或清单声明**：皮肤/身体/头发/服装按名字或清单声明，运行时按角色升级材质。不要靠「只有默认模型才有的 Wolf3D_*」这种隐性特权。

---

## 5. 运行时换算（对全部模型生效）

`studio-avatar.ts` 加载期做四处换算，维持「能站、能走、能换、不塌地」：

- **身高归一（等比缩放）**：测量 `Head` 骨世界 Y，整体缩放模型（绕脚底原点）到 `AVATAR_TARGET_HEAD_Y`（1.6 m）。等比缩放是干净的整体操作，不破坏 bind 姿态与动画绑定；换任意模型头顶/眼高一致，相机取景与视线俯仰不再随模型漂。步幅/起伏用缩放后的**世界髋高**反推，不受缩放影响。
- **走路标定**：`scale = 世界髋高 / Mixamo 厘米制髋高`。髋高取自 `hipsModelPos`（Hips 世界位置 − root 舞台锚点），不读 `Hips` 局部 `y`（Rocketbox 该值是 0）。
- **父链缩放补偿**：Hips 局部轨道按「父链世界缩放」折算，避免起伏/重心摆动被 0.01 缩放压成常量（身高归一的模型缩放也在此一并抵消）。
- **UAL 髋骨换算**：`remapUalHips` 把 UAL 片段的烘焙目标坐标按髋高比映射回本模型 Hips 局部坐标，脚贴地。

这四处只保证「能走、能站、不塌地、头顶一致」，**不是** rest 朝向的正式统一（大幅摆臂/舞蹈仍要 §4.4 的 bind pose 重定向）。要根治这一点还得回到 §4 重跑流水线。

---

## 6. 验收清单（换任意模型后）

1. 换任意模型，头顶世界 Y 一致（运行时等比缩放，`Head` 骨 → `AVATAR_TARGET_HEAD_Y` = 1.6 m）。验证脚本：`frontend/scripts/verify_height_norm.mjs`。
2. 站 / 走 / 鞠躬 / 舞不崩；走路有起伏、脚不滑（支撑脚趾滑移目标 0.02 m/s）。
3. 口型、眨眼可用（9 个必选 morph 齐全）。
4. 契约不合格时，加载期明确报错（缺骨骼 / 缺表情，逐条列名），模型不上台。
5. 回归：`npm run test:client` + `python3 tests/test_persona_apply.py` + `python3 tests/test_persona_binding.py` + `npm run build`。
