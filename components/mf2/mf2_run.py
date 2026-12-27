# -*- coding: utf-8 -*-
"""MF 2.0 一人分の一周(設計図 MF-V2.0 v6 の 3 章)。

読んだ位置から増えた行だけ読み → 入口の変換 → 書く前の確かめ(3.3)→ その日の紙に足す → 位置を進める。
記録の紙は一行も書き換えない・消さない。止まる時は何も変えずに止まって知らせる。
"""
import copy
import datetime
import hashlib
import json
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import mf2_backup
import mf2_formats as F
import mf2_position as P

MB = 1024 * 1024


class Hold(Exception):
    """その人だけ止める(何も変えない)。"""


def _key_r007(r):
    return (r.get("ts"), r.get("actor"), r.get("role"), r.get("type"), r.get("text"))


def _key_full(r):
    return json.dumps({k: v for k, v in r.items() if k != "raw"}, ensure_ascii=False, sort_keys=True)


def _short(fk):
    """照らしを続けている間に、位置の紙へ覚える行の指紋(短い番号)。"""
    return hashlib.sha256(fk.encode("utf-8")).hexdigest()[:24]


def _day(ts, tz):
    """ts を設定の時刻帯の日付に。読めない・時刻帯が無い時は None(書かない)。"""
    if not isinstance(ts, str) or not ts:
        return None
    try:
        dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(tz).strftime("%Y-%m-%d")


def _walk(path, depth, skip_dirs, held):
    """os.scandir で大きさと時刻だけを見る(紙を開かない・3.2 の 3)。(相対パス, フルパス, size, mtime_ns)。"""
    out = []
    if not os.path.isdir(path):
        raise Hold("生ログの置き場が読めません: %s" % path)   # 空の一覧を「済んだ」にしない(検証 00:41 の 2)

    def go(d, level, rel):
        try:
            it = list(os.scandir(d))
        except OSError as ex:
            if not rel:
                raise Hold("生ログの置き場が読めません: %s(%s)" % (path, ex))
            held.append({"file": rel, "reason": "棚が読めません: %s" % ex})
            return
        for e in it:
            r = e.name if not rel else rel + "\\" + e.name
            try:
                if level > 1:
                    if e.is_dir() and not (not rel and e.name in skip_dirs):
                        go(e.path, level - 1, r)
                elif e.is_file() and e.name.endswith(".jsonl"):
                    st = e.stat()
                    out.append((r, e.path, st.st_size, st.st_mtime_ns))
            except OSError as ex:
                held.append({"file": r, "reason": "読めません: %s" % ex})
    go(path, depth, "")
    return sorted(out)


def _complete_end(path, size):
    """size までの中の最後の改行の直後(recheck_until・v6 の補い)。"""
    end = size
    with open(path, "rb") as f:
        while end > 0:
            start = max(0, end - MB)
            f.seek(start)
            block = f.read(end - start)
            i = block.rfind(b"\n")
            if i >= 0:
                return start + i + 1
            end = start
    return 0


def _session_of(name):
    stem = name[:-6] if name.endswith(".jsonl") else name
    return stem[-36:]


class Cycle:
    def __init__(self, cfg, agent, backup=False, *, recover_codex=None):
        self.recover_codex = recover_codex
        self.cfg, self.agent, self.backup = cfg, agent, backup
        self.tz = ZoneInfo(cfg["timezone"])
        self.cap = int(cfg["max_read_mb"] * MB)
        self.action_keys = cfg.get("action_keys") or {}
        self.conv_parent = cfg.get("converters_parent")
        self.redacted_paths = tuple(cfg.get("redacted_paths", ()))
        self.st = {"added": 0, "skipped_no_ts": 0, "skipped_secret": 0, "skipped_bad": 0,
                   "held": [], "notices": [], "reread": 0, "bad_lines": []}
        self.rows = {}   # day -> [(ts, row, mode, origin)]  mode= tail / r007 / full
        self.older = set()
        self.prior = {}  # origin -> Counter(指紋 -> 前の周までにその紙から照らしの間に出てきた数)
        self.partial = []  # cc だけ= 末尾が書きかけの生ログ(済んだにしない・2026-11-11)

    def _bad(self, rel, at):
        """読めない生ログの行= 書かずに数え、最初の 20 か所の場所を結果の紙に残す(生ログには残っている)。"""
        self.st["skipped_bad"] += 1
        if len(self.st["bad_lines"]) < 20:
            self.st["bad_lines"].append({"file": rel, "byte": at})

    def _add(self, row, mode, origin=""):
        """origin= どの生ログの紙から来たか(照らす数え方で、紙ごとの数を分けるため)。"""
        d = _day(row.get("ts"), self.tz)
        if d is None:
            self.st["skipped_no_ts"] += 1
            return
        self.rows.setdefault(d, []).append((row.get("ts"), row, mode, origin))

    # ---- 生ログ 1 本 ----------------------------------------------------------------
    def _one_file(self, src, rel, path, size, mtime, files, new_files, seen_sessions):
        fmt, name, user = src["format"], self.agent["name"], src["user"]
        key = src["id"] + "|" + rel
        old = files.get(key)
        if old is None:
            ent = {"pos": 0, "size": 0, "mtime_ns": 0, "tail": "", "state": {"session": None, "pending": {}},
                   "main": None, "more": False, "recheck_until": 0}
            if fmt == "codex" and _session_of(rel) in seen_sessions:
                # 新しい世代の紙(3.2 の 5)。保全の係が写している途中に初めて見ても照らしが切れないよう、
                # 境目は「今の完成した行の終わり」と「同じ会話の古い世代で読み終えた位置」の大きい方
                ent["recheck_until"] = max(_complete_end(path, size), seen_sessions[_session_of(rel)])
        else:
            ent = copy.deepcopy(old)
            if fmt == "cc" and ent.get("missing_at_adoption"):
                # ★2026-11-11: 位置を引き継いだ時に無かった生ログが同じ名前で現れた。0 から読み直さず、その 1 本だけ止めて知らせる
                #   (下の縮み・頭の照らしより先に見る。位置を確かめてから印を外す= 設計図 CCをMF2へ移す 4 章の 5)
                self.st["held"].append({"file": rel, "reason": "位置を引き継いだ時に無かった生ログが現れました(位置を確かめるまで読まない)"})
                new_files[key] = old
                return
            check_header = fmt == "codex" and ent.get("main") is not True and ent["pos"] == 0
            if not check_header and not ent.get("more") and ent["size"] == size and ent["mtime_ns"] == mtime:
                if ent.get("partial"):
                    self.partial.append(rel)
                new_files[key] = ent
                return
        mode = "r007" if fmt == "cc" else "tail"
        if old is not None and (size < ent["pos"] or (ent["pos"] > 0 and P.tail_hash(path, ent["pos"]) != ent["tail"])):
            if fmt == "cc":   # 今の決まり(7abe176)= その 1 本だけ 0 から読み直す
                ent.update(pos=0, state={"session": None, "pending": {}})
                self.st["reread"] += 1
                self.st["notices"].append({"file": rel, "notice": "縮んだか頭が変わったので 0 から読み直した"})
            else:
                raise Hold("%s: 生ログが縮んだか、境目が変わりました(読まずに止めた)" % rel)
        if fmt == "codex" and ent.get("main") is not True:
            if ent["pos"] != 0 or not F.admit_codex(self, src, rel, path, size, mtime, ent, old is not None):
                new_files[key] = ent
                return
            if old is not None:
                # A pending or reviewed file may overlap a previously ingested generation.
                ent["recheck_until"] = max(ent.get("recheck_until", 0), _complete_end(path, size))
        if ent.get("recheck_until", 0) > ent["pos"] or (fmt == "codex" and rel in self.older):
            mode = "full"
        pos = ent["pos"]
        want = min(self.cap, size - pos)
        with open(path, "rb") as f:
            f.seek(pos)
            buf = f.read(want)
        nl = buf.rfind(b"\n")
        if nl < 0:
            if want >= self.cap:
                self.st["held"].append({"file": rel, "reason": "一行が max_read_mb を越えています(位置は進めない)"})
            else:
                ent.update(size=size, mtime_ns=mtime, more=False)   # 書きかけの行を待つ
                if fmt == "cc":
                    if want > 0:    # ★2026-11-11: 末尾が書きかけ= 済んだにしない(位置は進めない)
                        ent["partial"] = True
                        self.partial.append(rel)
                    else:
                        ent.pop("partial", None)
            new_files[key] = ent
            return
        new_pos = pos + nl + 1
        state = ent["state"]
        conv = None if fmt == "cc" else F.converter(fmt, self.conv_parent)
        stem = os.path.splitext(os.path.basename(rel))[0]
        # 照らし(full)を続けている紙は、前の周までにその紙から出てきた数も数える(64MB の境目で周に分かれても数を失わない・検証 01:05)
        seen_full = Counter(ent.get("full_seen") or {}) if (mode == "full" and fmt == "codex") else None
        if seen_full is not None:
            self.prior[key] = Counter(seen_full)
        off = pos
        # ★2026-11-11 cc だけ: 完成した行が読めない・取り込む行の時刻が読めない時は、黙って飛ばさず、その行の手前で位置を止めて知らせる。
        #   その 1 本だけ止める(ほかの生ログは続ける)。行が直るか読み解きが直れば、同じ位置から一度だけ入る(設計図 CCをMF2へ移す 3 章・9 章)
        stop_at, stop_why = None, ""
        for raw in buf[:nl + 1].split(b"\n")[:-1]:
            at, off = off, off + len(raw) + 1
            try:
                # 壊れた文字を別の文字に置き換えない(元の言葉を変えない・検証 00:41 の 3)。読めない行は書かずに数える
                rec = json.loads(raw.decode("utf-8"))
            except ValueError:
                if fmt == "cc":
                    stop_at, stop_why = at, "完成した行が読めません"
                    break
                self._bad(rel, at)
                continue
            if not isinstance(rec, dict):
                if fmt == "cc":
                    stop_at, stop_why = at, "完成した行の形が違います"
                    break
                self._bad(rel, at)
                continue
            if fmt == "cc":
                out = F.extract_cc(rec, name, user, self.action_keys, redacted_paths=self.redacted_paths)
                for r in out:
                    r["session"] = r.get("session") or stem
                if any(r.get("type") in src["kinds"] and _day(r.get("ts"), self.tz) is None for r in out):
                    stop_at, stop_why = at, "取り込む行の時刻が読めません"
                    break
            else:
                state["received_at"] = None   # common.row が読む所(3.2 の 6)
                try:
                    out = [F.clean_converted(r) for r in conv(rec, state, name, user)]
                except (ValueError, KeyError, TypeError, AttributeError):
                    self._bad(rel, at)
                    continue
                finally:
                    state.pop("received_at", None)
            for r in out:
                if r.get("type") not in src["kinds"]:
                    continue
                if (r.get("type") == "action" and fmt != "cc"
                        and F.is_secret(r.get("text") or "", self.redacted_paths)):
                    self.st["skipped_secret"] += 1
                    continue
                if seen_full is not None and _day(r.get("ts"), self.tz) is not None:
                    seen_full[_short(_key_full(r))] += 1
                self._add(r, mode, key)
        more = pos + want < size
        if stop_at is not None:
            new_pos = stop_at
            more = True   # 毎周この行で止まって知らせ続ける(大きさを覚えて黙らない・済んだにしない)
            self.st["held"].append({"file": rel, "byte": stop_at,
                                    "reason": stop_why + "(位置はこの行の手前で止めた・この生ログの後ろは読まない)"})
        ent.update(pos=new_pos, size=size, mtime_ns=mtime, tail=P.tail_hash(path, new_pos),
                   state=state, more=more)
        if fmt == "cc":
            if stop_at is None and not more and new_pos < size:   # 最後の改行の後ろに書きかけが残っている
                ent["partial"] = True
                self.partial.append(rel)
            else:
                ent.pop("partial", None)
        if ent.get("recheck_until", 0) and new_pos >= ent["recheck_until"]:
            ent["recheck_until"] = 0
        # 照らしがまだ続く紙だけ、出てきた数を位置と一緒に一回で確定する(照らしが終われば消す)
        if seen_full is not None and (ent.get("recheck_until", 0) > new_pos or rel in self.older):
            ent["full_seen"] = dict(seen_full)
        else:
            ent.pop("full_seen", None)
        new_files[key] = ent

    def _claudeai(self, src, files, new_files):
        path = src["path"]
        st = os.stat(path)
        key = src["id"] + "|" + os.path.basename(path)
        old = files.get(key)
        if old and old["size"] == st.st_size and old["mtime_ns"] == st.st_mtime_ns:
            new_files[key] = old
            return
        with open(path, encoding="utf-8") as f:   # 壊れた文字は置き換えない(読めなければ止まる)
            data = json.load(f)
        for r in F.rows_claudeai(data, self.agent["name"], src["user"], self.action_keys,
                                 redacted_paths=self.redacted_paths):
            self._add(r, "full", key)   # 書き出しが変わった時は全部の日を照らす(3.4)
        new_files[key] = {"pos": st.st_size, "size": st.st_size, "mtime_ns": st.st_mtime_ns,
                          "tail": "", "state": {}, "main": True, "more": False, "recheck_until": 0}

    # ---- 書く前の確かめ(3.3)と足す ----------------------------------------------------
    def _prepare(self, days):
        rec_dir = self.agent["records"]
        plan, baseline = {}, {}
        for d in sorted(self.rows):
            p = os.path.join(rec_dir, d + ".jsonl")
            size = os.path.getsize(p) if os.path.exists(p) else 0
            if size:
                with open(p, "rb") as f:
                    f.seek(size - 1)
                    if f.read(1) != b"\n":
                        raise Hold("%s: 記録の紙の最後が書きかけです(触らずに止めた)" % d)
            known = days.get(d)
            tail = Counter()
            if known is None:
                baseline[d] = size
            elif size > known:
                with open(p, "rb") as f:
                    f.seek(known)
                    for line in f.read(size - known).split(b"\n"):
                        if line.strip():
                            tail[_key_full(json.loads(line.decode("utf-8")))] += 1
            elif size < known:
                raise Hold("%s: 記録の紙が覚えより小さくなっています(触らずに止めた)" % d)
            modes = {m for _, _, m, _ in self.rows[d]}
            r007, full = set(), Counter()
            if ("r007" in modes or "full" in modes) and size:
                with open(p, "rb") as f:
                    for line in f.read().split(b"\n"):
                        if line.strip():
                            r = json.loads(line.decode("utf-8"))
                            r007.add(_key_r007(r))
                            full[_key_full(r)] += 1
            plan[d] = (p, size, tail, r007, full)
        return plan, baseline

    def _write(self, plan):
        sizes = {}
        for d, (p, size, tail, r007, full) in plan.items():
            out = []
            rows_d = sorted(self.rows[d], key=lambda x: x[0])
            # 照らす行(full= 同じ会話の別の世代の写し・書き出しの置き直し)の数え方(検証 00:57 の 1):
            # 同じ中身の行は「一本の紙の中で出てきた数」の一番多い紙の数だけ在ればよい(写しは足し算しない)。
            # その日の紙に既に在る数を引いた残りだけ書く。止まった後の照らし(tail)とは分けて、同じ 1 行を二度引かない
            per = {}
            for _, r, mode, origin in rows_d:
                if mode == "full":
                    per.setdefault(_key_full(r), Counter())[origin] += 1
            need = {}
            for k, c in per.items():
                h = _short(k)
                # 紙ごとの数= 前の周までの数 + この周の数(照らしを続けている他の紙の前の周までの数も比べる)
                most = max(self.prior.get(o, {}).get(h, 0) + n for o, n in c.items())
                most = max([most] + [p.get(h, 0) for p in self.prior.values()])
                need[k] = most - full[k]
            for _, r, mode, origin in rows_d:
                fk = _key_full(r)
                if mode == "full":
                    if need.get(fk, 0) <= 0:
                        continue
                    need[fk] -= 1
                    out.append(json.dumps(r, ensure_ascii=False))
                    continue
                if tail[fk] > 0:
                    tail[fk] -= 1
                    continue
                if mode == "r007":
                    k = _key_r007(r)
                    if k in r007:
                        continue
                    r007.add(k)
                out.append(json.dumps(r, ensure_ascii=False))
            if not out:
                # 再送の行を照らし終えて何も書かなかった日も、境目を今の大きさへ進める(位置と一緒に確定する)。
                # 進めないと、確かめ終えた末尾を次の周もまだの範囲として照らし、後の同じ行を誤って落とす(検証 00:41 の 4)
                sizes[d] = size
                continue
            # 新しい紙・空の紙はその人の設定の形(8 章の eol)。既存の紙は下で末尾の形に合わせる
            eol = b"\n" if self.agent.get("eol") == "lf" else b"\r\n"
            if size:
                with open(p, "rb") as f:
                    f.seek(max(0, size - 2))
                    last = f.read(2)
                eol = b"\r\n" if last == b"\r\n" else b"\n"
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "ab") as f:
                f.write(eol.join(s.encode("utf-8") for s in out) + eol)
                f.flush()
                os.fsync(f.fileno())
            sizes[d] = os.path.getsize(p)
            self.st["added"] += len(out)
        return sizes

    # ---- 一周 -----------------------------------------------------------------------
    def run(self):
        t0 = time.time()
        a = self.agent
        intake = a["intake"]
        pos_path = os.path.join(intake, "mf2_position.json")
        status = {"time": datetime.datetime.now(self.tz).isoformat(timespec="seconds"),
                  "agent": a["name"], "ok": False, "complete": False}
        # 設定の知らせ(記録の保存の成否とは別に出す)= 本人の紙が誤っていて前回の設定で動いている時・全員で一つの値が控えの時
        warn = (a.get("_config") or {}).get("warning")
        status["config_ok"] = not warn
        if warn:
            status["config_warning"] = warn
        common_warn = (self.cfg.get("common") or {}).get("warning")
        if common_warn:
            status["common_warning"] = common_warn
        stage = "output"  # Creating/acquiring the local checkpoint lock may fail.
        try:
            with P.AgentLock(os.path.join(intake, "mf2.lock")):
                stage = "input"
                pos = P.load(pos_path)
                if pos is None:
                    raise Hold("位置の紙がありません(切り替えの一手で作る・11 章)")
                files, days = pos["files"], pos["days"]
                new_files = dict(files)
                for src in a["sources"]:
                    if src["format"] == "claudeai":
                        self._claudeai(src, files, new_files)
                        continue
                    listing = _walk(src["path"], src["depth"], set(src.get("skip_dirs") or []), self.st["held"])
                    seen = {}   # 会話の番号 → その会話の紙で読み終えた一番先の位置
                    for k, e in files.items():
                        if k.startswith(src["id"] + "|"):
                            s = _session_of(k.split("|", 1)[1])
                            seen[s] = max(seen.get(s, 0), e.get("size", 0), e.get("pos", 0))
                    # 同じ会話の紙が二本以上ある時、名前の順で最後でない(古い世代の)紙の残りも全部の日と照らす
                    newest = {}
                    for rel, _, _, _ in listing:
                        newest[_session_of(rel)] = rel
                    self.older = {rel for rel, _, _, _ in listing if newest[_session_of(rel)] != rel}
                    present = set()
                    for rel, path, size, mtime in listing:
                        if any(s in os.path.basename(rel) for s in src.get("skip_names") or []):
                            continue
                        key = src["id"] + "|" + rel
                        present.add(key)
                        self._one_file(src, rel, path, size, mtime, files, new_files, seen)
                        s = _session_of(rel)   # 同じ周の中で先に読んだ紙も、次の世代の見分けに使う
                        seen[s] = max(seen.get(s, 0), new_files.get(key, {}).get("size", 0))
                    for k in files:
                        if k.startswith(src["id"] + "|") and k not in present and not any(
                                s in k for s in src.get("skip_names") or []):
                            self.st["notices"].append({"file": k, "notice": "生ログがありません(位置は残す)"})
                if self.recover_codex is not None and not getattr(self, "review_key", None):
                    raise Hold("codex_review_not_current")
                stage = "output"
                plan, baseline = self._prepare(days)
                if baseline:
                    P.atomic_json(pos_path, {"version": 1, "files": files, "days": dict(days, **baseline)})
                sizes = self._write(plan)
                new_days = dict(days, **baseline)
                new_days.update(sizes)
                P.atomic_json(pos_path, {"version": 1, "files": new_files, "days": new_days})
                if self.recover_codex is not None:
                    self.st["codex_recovered"] = self.review_key
                status["ok"] = not self.st["held"]
                status["complete"] = status["ok"] and not any(e.get("more") for e in new_files.values())
                if self.partial:   # ★2026-11-11 cc: 末尾が書きかけの間は「全部済んだ」にしない(次の周で完成した行を読む)
                    status["complete"] = False
                    for rel in self.partial:
                        self.st["notices"].append({"file": rel, "notice": "末尾が書きかけ(完成を待つ・位置は最後の改行まで)"})
                if self.backup:
                    # 守りの係は錠の中で回す(同じ人を二か所から呼んでも、同じ所を二度写さない)
                    b = mf2_backup.run(self.cfg, a)
                    status.update(b)
                    if b.get("backup_held"):
                        status["ok"] = False
                        status["complete"] = False
        except P.LockBusy:
            status["notices"] = [{"notice": "前の周が動いています(飛ばした)"}]
            status["ok"] = self.recover_codex is None
            return status
        except (Hold, P.PositionError, OSError, ValueError) as e:
            self.st["held"].append({"stage": stage, "oserror": isinstance(e, OSError), "reason": str(e)})
        except Exception as e:   # 思いがけない誤りも、その人だけ止めて知らせる(他の人の周を巻き込まない)
            self.st["held"].append({"stage": stage, "oserror": False, "reason": "思いがけない誤り: %r" % (e,)})
        if self.st["held"]:      # 止めた訳が一つでもあれば「済んだ」にしない(守りの係の失敗も・検証 00:57 の 2)
            status["ok"] = False
            status["complete"] = False
        for held in self.st["held"]:
            held.setdefault("stage", "input")
            held.setdefault("oserror", False)
        status.update(self.st)
        status["seconds"] = round(time.time() - t0, 3)
        try:
            P.atomic_json(os.path.join(intake, "mf2_status.json"), status)
        except OSError as e:
            self.st["held"].append({"stage": "output", "oserror": True, "reason": "status: " + str(e)})
            status["ok"] = status["complete"] = False
        return status


def _not_run(name, reason):
    """設定で外した人・見つからない人の結果(紙には何も書かない)。"""
    return {"agent": name, "ok": False, "complete": False, "config_ok": False,
            "held": [{"stage": "config", "oserror": False, "reason": reason}]}


def run_all(cfg, names=None, backup=False, *, recover_codex=None):
    agents = [a for a in cfg["agents"] if not names or a["name"] in names]
    if recover_codex is not None and (not names or len(names) != 1 or len(agents) != 1):
        return [_not_run("", "codex_review_requires_one_agent")]
    with ThreadPoolExecutor(max_workers=cfg["max_parallel"]) as ex:
        out = list(ex.map(lambda a: Cycle(cfg, a, backup, recover_codex=recover_codex).run(), agents))
    # 外した人は、名指しされた時と全員の時に失敗として返す(空を成功に見せない・検証 12:08 の 3)
    ran = {a["name"] for a in agents}
    for e in cfg.get("excluded") or []:
        if e.get("name") not in ran and (not names or e.get("name") in names):
            out.append(_not_run(e.get("name") or e.get("file"), "%s: %s" % (e.get("kind"), e.get("reason"))))
    for n in sorted(names or []):
        if n not in ran and not any(e.get("name") == n for e in cfg.get("excluded") or []):
            out.append(_not_run(n, "設定の紙に見つかりません(紙が消された・名前が違う)"))
    return out
