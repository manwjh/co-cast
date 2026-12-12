// 「在场感」的模式：RTC 决策 → 头像/光晕的状态语义。只有类型，没有运行时。

export type PresenceMode =
  | 'idle'
  | 'listen'
  | 'think'
  | 'speak'
  | 'delegate'
  | 'decide'
  | 'interrupted'
  | 'proactive'
