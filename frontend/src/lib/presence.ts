// 「在场感」的模式：RTC 决策 → 头像/光晕的状态语义。
//
// 历史：这里原来还有一套命令式 rAF 驱动（光晕 + 谁在说），依赖 face.ts 与
// audio-display.ts。那两个文件连同舞台旧页一起被删掉了，这个模块只剩类型。

export type PresenceMode =
  | 'idle'
  | 'listen'
  | 'think'
  | 'speak'
  | 'delegate'
  | 'decide'
  | 'interrupted'
  | 'proactive'
