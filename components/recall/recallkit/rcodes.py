"""Display-only Recall diagnostics. No profile, service or storage dependencies."""
import re

VERSION = 1
TABLE = {
    "stale_index": ("R101", "索引更新待ち。今回の範囲への影響は不明。更新後に再確認", "Index pending. Impact on this range unknown. Check after refresh"),
    "not_imported": ("R102", "会話の取り込み待ち。取り込み後に再確認", "Conversation import pending. Check after import"),
    "unread_refs": ("R103", "時間切れ。未読候補を確認", "Timed out. Check unopened candidates"),
    "source_unreadable": ("R201", "記録元の読み取り失敗。ファイルの有無と権限を確認", "Read failed. Check source availability and permissions"),
    "source_changed": ("R202", "記録元の照合失敗。原文の変更や欠落を確認", "Source verification failed. Check for changed or missing records"),
    "index_failed": ("R203", "索引処理に失敗。索引の診断を確認", "Index operation failed. Inspect diagnostics"),
    "index_not_ready": ("R203", "索引の準備中または未作成。構築状況を確認", "Index not ready. Check build status"),
    "index_model_mismatch": ("R203", "索引とモデルが不一致。使用モデルを確認", "Index model mismatch. Check model selection"),
    "migration_required": ("R203", "移行が必要。管理者に版の確認を依頼", "Migration required. Ask an administrator to check versions"),
    "invalid_source": ("R203", "記録元が無効。登録を確認", "Invalid source. Check registration"),
    "semantic_index_unavailable": ("R203", "意味検索の索引を利用できません。索引の状態を確認", "Semantic index unavailable. Check its status"),
    "encoder_unavailable": ("R203", "変換モデルを利用できません。稼働状態を確認", "Encoder unavailable. Check availability"),
    "boundary_unavailable": ("R204", "会話の区切りを特定できません。日時を指定して確認", "Boundary unavailable. Check by date and time"),
    "invalid_request": ("R301", "要求形式を確認", "Check request syntax"),
    "invalid_time": ("R301", "日時と範囲の順序を確認", "Check time range and order"),
    "time_requires_date": ("R301", "時刻に日付を追加", "Include a date with the time"),
    "invalid_timestamp": ("R301", "日時の形式を確認", "Check timestamp format"),
    "invalid_owner": ("R302", "記録の持ち主の指定を確認", "Check the owner"),
    "kind_mismatch": ("R302", "記録の種類と対象を確認", "Check record type and scope"),
    "scope_denied": ("R302", "参照範囲の権限を確認", "Check access permissions"),
    "config_error": ("R303", "設定ファイルを確認", "Check configuration"),
    "config_mismatch": ("R303", "設定が不一致。接続先と設定の版を確認", "Configuration mismatch. Check endpoint and versions"),
    "feature_not_enabled": ("R303", "機能が無効。利用設定を確認", "Feature disabled. Check settings"),
    "semantic_disabled": ("R303", "意味検索が無効。検索設定を確認", "Semantic search disabled. Check settings"),
    "needs_selection": ("R304", "候補を番号で選択", "Select a candidate by number"),
    "no_records": ("R305", "対象の記録元がありません。持ち主と登録を確認", "No record source. Check owner and registration"),
    "invalid_cursor": ("R401", "続きの指定が無効。元の条件で再取得", "Invalid continuation. Repeat the original request"),
    "cursor_expired": ("R401", "続きの期限切れ。元の条件で再取得", "Continuation expired. Repeat the original request"),
    "source_generation_expired": ("R401", "参照した索引の世代が失効。元の条件で再取得", "Index generation expired. Repeat the original request"),
    "daemon_restarted": ("R401", "常駐が再起動。元の条件で再取得", "Service restarted. Repeat the original request"),
    "cursor_capacity": ("R402", "継続枠が満杯。時間をおいて再取得", "Continuation capacity reached. Retry later"),
    "queue_full": ("R402", "受付が混雑。時間をおいて再取得", "Queue full. Retry later"),
    "already_running": ("R402", "既に実行中。稼働状況を確認", "Already running. Check service status"),
    "timeout": ("R403", "時間切れ。表示済みの分は有効。全件取得は未確認。範囲を絞って再取得", "Timed out. Displayed results remain valid. Retry a narrower range"),
    "response_too_large": ("R404", "応答が大きすぎます。範囲を絞って再取得", "Response too large. Narrow the range"),
    "response_id_mismatch": ("R404", "応答IDが不一致。接続先を確認", "Response ID mismatch. Check the endpoint"),
    "stale_revision": ("R303", "共有設定の版が不一致。最新の設定を再確認", "Shared settings revision mismatch. Check the latest settings"),
    "publish_state_uncertain": ("R303", "共有設定の反映状態が未確定。再操作前に管理者が確認", "Shared settings state uncertain. Verify before retrying"),
    "diagnostic_delivery_failed": ("R404", "診断の配送失敗。診断の受付を確認", "Diagnostic delivery failed. Check the receiver"),
    "unknown": ("R999", "未分類。処理段階と内部コードを確認", "Unclassified. Check stage and internal code"),
}


def _label(value):
    return value if isinstance(value, str) and re.fullmatch(r"[\w.:-]{1,96}", value) else ""


def reasons(value):
    """Keep independent causes; never infer a missing path or OS error."""
    groups = {}
    items = value.get("missing_sources") or []
    if not isinstance(items, (list, tuple)):
        items = [None]
    else:
        items = list(items)
    if value.get("semantic_status") == "timeout" and value.get("retrieval_status") == "partial":
        items.append({"error_code": "timeout", "stage": "semantic"})
    if value.get("status") == "needs_selection":
        items.append({"error_code": "needs_selection"})
    if (not value.get("ok",True) or value.get("status") == "error") and not items and not value.get("error_code"):
        items.append(None)
    if value.get("error_code"):
        items.append(value)
    if not items and value.get("retrieval_status") == "partial":
        items.append(None)
    for item in items:
        item = item if isinstance(item, dict) else {}
        code = _label(item.get("error_code")) or "unknown"
        stage = _label(item.get("stage"))
        source = _label(item.get("source_id"))
        number = TABLE.get(code, TABLE["unknown"])[0]
        if stage and stage not in ("read", "index", "tail", "bridge", "semantic", "original", "import"):
            number = "R999"
        if code == "stale_index" and stage not in ("index", "tail", ""):
            number = "R999"
        if code == "not_imported" and stage not in ("import", ""):
            number = "R999"
        targets = groups.setdefault((number, code, stage), [])
        if source and source not in targets:
            targets.append(source)
    return groups


def lines(value, lang="ja", seen=None):
    ja = lang == "ja"
    for (number, code, stage), targets in sorted(reasons(value).items()):
        # Only deduplicate the same warning across candidates in this request.
        if seen is not None and targets:
            fresh = [t for t in targets if (number,code,stage,t) not in seen]
            if not fresh:
                continue
            seen.update((number,code,stage,t) for t in fresh)
            targets = fresh
        key = "unknown" if number == "R999" else code
        message = TABLE[key][1 if ja else 2]
        if code == "timeout" and stage == "semantic":
            message = "意味検索が時間切れ。範囲を絞って再確認" if ja else "Semantic search timed out. Narrow the range"
        if code == "source_changed" and stage == "index":
            message += "（この記録元の追記を保留）" if ja else " (append on hold for this source)"
        detail = [code]
        if stage:
            detail.append(stage)
        if targets:
            detail.append(("記録元 " if ja else "source ") + ", ".join(targets[:3]))
            if len(targets) > 3:
                detail.append(("ほか" if ja else "+") + str(len(targets)-3))
        yield f"[Recall {number}] {message} ({' / '.join(detail)})"


def short(value, limit=30):
    """Short candidate status. Preserve existing trigger words and display budget."""
    groups = reasons(value)
    if not groups:
        return ""
    priority = ("R202", "R201", "R203", "R204")
    def order(key):
        n = key[0]
        return (priority.index(n) if n in priority else
                7 if n in ("R101","R102") else 6 if n=="R103" else 5, key)
    keys = sorted(groups, key=order)
    number, code, _ = keys[0]
    label = "検索失敗" if value.get("ok") is False else "一部取得"
    tail = "" if len(keys)==1 else " ほか"+(keys[1][0] if len(keys)==2 and keys[1][0]!=number else str(len(keys)-1)+"件")
    prefix = f"{label} {number}"
    if len(prefix+tail)>limit:
        tail = " 他"+(keys[1][0] if len(keys)==2 and keys[1][0]!=number else str(len(keys)-1)+"件")
    if limit == 15 and not tail and label == "一部取得":
        return prefix+" 網羅せず"
    if len(prefix+tail+code)+1 <= limit:
        return prefix+" "+code+tail
    return prefix+tail
