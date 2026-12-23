# Memory layer

The memory layer looks for past conversations only when you use a phrase on its list.

メモリーレイヤーは、あらかじめ決めた合図の言葉を使ったときだけ、過去の会話を探します。

[docs/spec/memory_layer.md](../../docs/spec/memory_layer.md) §7 · [docs/ja/spec/memory_layer.md](../../docs/ja/spec/memory_layer.md) §7

Copy `memory_layer.py` and [recallkit](../recall/recallkit/) into a fresh working directory. Save the trigger settings from section 7 as `memory_layer.json` there. The bundled settings use Japanese cues. Place the Recall example files under `library/profiles/` as shown in section 7.
