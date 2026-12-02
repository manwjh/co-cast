# -*- coding: utf-8 -*-
"""应用编排层：bus / http / turn / audio / director / brain。

依赖方向单向：http → turn → (audio, director) → (voice, brain) → show。
这里不 import 厂商 SDK，不 import server / live（CLI）。
"""
