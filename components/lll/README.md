# LLL

LLL displays topics people saved and the boundaries between conversations.

LLL は人が残した話題と会話の区切りを表示します。

[docs/spec/lll.md](../../docs/spec/lll.md) §6 · [docs/ja/spec/lll.md](../../docs/ja/spec/lll.md) §6

Copy this directory to a fresh workspace. Inside the copy, use the bundled demo configuration with `LLL_CONFIG` unset. Run `python -B -X utf8 topic.py demo "Prepare the field notebook"` twice, then `python -B -X utf8 -c "import lll_inject; print(lll_inject.safe_render('demo'))"`. The example writes under `data/`.
