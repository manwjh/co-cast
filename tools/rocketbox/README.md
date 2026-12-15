# Rocketbox → 舞台可用 GLB

把 [Microsoft Rocketbox](https://github.com/microsoft/Microsoft-Rocketbox)（MIT，115 个人物）
的 FBX 转成本项目能直接挂的 GLB。产物已一次性入库（当前 110 个，儿童已移除；
一个人 5–9 MB，全库约 1.1 GB），不要重跑把新版本塞进仓库。

> 规范见 [`docs/avatar-onboarding.md`](../../docs/avatar-onboarding.md)。这份 README 只说
> 「这个流水线做了什么、还差什么」。

## 为什么需要转

Rocketbox 是 3ds Max 导出的：骨架叫 `Bip01 Pelvis` / `Bip01 L_UpperArm`（Biped 命名），
表情是 `AK_01…AK_52` + `AA_VI_*` 口型通道，贴图是 TGA。项目认的是 ReadyPlayerMe 那 20 根骨
（`Hips` / `LeftArm` / …）和 `viseme_aa` / `eyeBlinkLeft` 这套名字，所以要做四件事：

1. 骨名映射成 RPM 那 20 根（`convert3.html` 里的 `BONES` 表）
2. 175 个表情通道里只留项目会驱动的 33 个，并按新名字重建（`MORPHS` 表）
3. TGA 转 JPEG（`prep.py`），塞回 GLB（`patch.py`）
4. morph 稀疏化 + 丢掉用不到的 bufferView（`patch.py`），12 MB → 8 MB 左右

## 怎么跑

以下只用于本地重烘 / 核对；重跑产物不要再提交到仓库。

需要 `/Applications/Google Chrome.app`、`assimp` 之外的纯 Python 依赖（Pillow）。
不需要 Blender。

```sh
# 1. 起一个静态服务（页面里用 three 的 FBXLoader 读 FBX、GLTFExporter 写 GLB）
python3 tools/rocketbox/serve.py 8900 &

# 2. 批量转（默认从 ~/Downloads/Microsoft-Rocketbox-master.zip 读，可改 ROCKETBOX_ZIP）
python3 tools/rocketbox/batch.py

# 3. 产物在 tools/rocketbox/_out/，拷进前端资源目录
cp tools/rocketbox/_out/*.glb frontend/public/avatars/rocketbox/
```

然后 `frontend/src/lib/rocketbox-presets.ts` 里那 110 条就是对应清单（id 与文件名一致；儿童已移除）。

## 产出分级：adapted（不是 native）

Rocketbox 转出来是 `adapted` 档，不是 `native`。三处没统一（对应规范 §4）：

1. **根节点名已对齐**（`convert3.html` 现在导出的根叫 `Armature`），但下面仍有
   一层 `0.01` 缩放（`inner`）和 `Bip01` 的位移节点——`Hips` 局部位置仍是 `(0,0,0)`，
   米制髋高写在父节点上。前端的走路标定 / UAL 绑定靠运行时换算（`hipsModelPos` +
   父链缩放补偿）救场。
2. **rest 朝向没重定向**：只改了骨名没重烘 bind pose，靠 `anim/clipcal.ts` 的片段标定
   把片段平均姿态对齐到站姿。大幅摆臂 / 舞蹈不如原生 RPM 模型自然。
3. **身高已由运行时归一**：`studio-avatar.ts` 等比整体缩放，把所有模型眼高统一到 1.6 m（儿童形象已从系统移除，不再有体型分档问题）。

要升 `native`，得在这条流水线里补三件事（都是「入库前」，不是运行时）：

- **scale 烘焙**：把 `inner` 的 0.01 与 `Bip01` 位移 bake 进几何/骨骼，让 `Hips` 局部位置
  米制非零、父链无缩放。需要同时重烘 `skin.inverseBindMatrix`，否则蒙皮错位。
- **rest 朝向重定向**：把每根骨骼的 bind pose 转到 Mixamo 同向，并重烘蒙皮。
  可以用 `convert3.html` 里已经加载的 `walking.fbx` rest（`srcRest`）当参考。
- **身高归一**：运行时已做（等比缩放眼高到 1.6 m），无需在此重复；儿童形象已移除。

剩下两处都涉及「改 bind pose + 重烘蒙皮」，`FBXLoader → GLTFExporter` 脚本做不到，
建议在 Blender（或专门的 retarget 工具）里做一次，再走本流水线做改名 / morph / 贴图 / 压缩。

## 已知限制

- `Female_Adult_16` 源文件没有材质和表情通道，转出来是白模，已从清单里去掉。
- 少数角色的贴图叫 `_color_acu.tga` 这种带后缀的形式，`prep.py` 按 `_color` 前缀匹配，
  已经在里面处理了。
