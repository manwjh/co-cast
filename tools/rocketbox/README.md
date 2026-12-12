# Rocketbox → 舞台可用 GLB

把 [Microsoft Rocketbox](https://github.com/microsoft/Microsoft-Rocketbox)（MIT，115 个人物）
的 FBX 转成本项目能直接挂的 GLB。产物不入库（一个人 5–9 MB，全库 1.1 GB），
需要时本机重跑一遍即可。

## 为什么需要转

Rocketbox 是 3ds Max 导出的：骨架叫 `Bip01 Pelvis` / `Bip01 L_UpperArm`（Biped 命名），
表情是 `AK_01…AK_52` + `AA_VI_*` 口型通道，贴图是 TGA。项目认的是 ReadyPlayerMe 那 20 根骨
（`Hips` / `LeftArm` / …）和 `viseme_aa` / `eyeBlinkLeft` 这套名字，所以要做四件事：

1. 骨名映射成 RPM 那 20 根（`convert3.html` 里的 `BONES` 表）
2. 175 个表情通道里只留项目会驱动的 33 个，并按新名字重建（`MORPHS` 表）
3. TGA 转 JPEG（`prep.py`），塞回 GLB（`patch.py`）
4. morph 稀疏化 + 丢掉用不到的 bufferView（`patch.py`），12 MB → 8 MB 左右

## 怎么跑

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

然后 `frontend/src/lib/rocketbox-presets.ts` 里那 114 条就是对应清单（id 与文件名一致）。

## 已知限制

- **rest 朝向没有重定向**：只改了骨名，没重烘 bind pose。舞台的片段标定（`anim/clipcal.ts`）
  会把片段平均姿态对齐到站姿，能救回大部分，但大幅摆臂/舞蹈这类动作不如原生 RPM 模型自然。
  要彻底解决得在 Mixamo 重定向一遍，或写一个真·retarget（改 bind pose + 重烘蒙皮）。
- `Female_Adult_16` 源文件没有材质和表情通道，转出来是白模，已从清单里去掉。
- 少数角色的贴图叫 `_color_acu.tga` 这种带后缀的形式，`prep.py` 按 `_color` 前缀匹配，
  已经在里面处理了。
