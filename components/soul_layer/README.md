# SOUL layer

The SOUL layer example uses a hook to supply instructions about tone and rules before a reply.

SOUL レイヤーの例では、返答の前に話し方や決まりをフックで渡します。

[docs/spec/soul_layer.md](../../docs/spec/soul_layer.md) §5 · [docs/ja/spec/soul_layer.md](../../docs/ja/spec/soul_layer.md) §5

Run `echo {} | python -B -X utf8 soul_hook.py` here. Use `--document` with a separate UTF-8 file to try different instructions. This standalone example uses local time with a UTC offset. Section 5 shows the original hook test.
