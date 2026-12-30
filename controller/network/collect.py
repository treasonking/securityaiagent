"""Resume-able reading of operator-selected local logs. Files are only ever opened for shared reading."""
from collections import Counter
from fnmatch import fnmatch
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import time

from controller.network import alerts, assets
from controller.network.osinfo import is_local, open_shared
from controller.network.parsers import parse
from offline_detection.records import SECOND

CHUNK = 1 << 20
MAX_LINE = 1 << 16
SAMPLE = 256
MAX_FILES = 64
MAX_ENTRIES = 2000
FOLLOW_SECONDS = 600


def folder_path(value):
    """An existing local directory reached without links."""
    text = str(value).strip().strip('"')
    if not text or text.startswith(("\\\\", "//")) or not os.path.isabs(text) or "\0" in text:
        raise ValueError("이 PC의 전체 폴더 경로를 입력하세요")
    path = Path(os.path.normpath(text))
    if not is_local(str(path)):
        raise ValueError("네트워크 드라이브는 사용할 수 없습니다")
    try:
        if not path.is_dir():
            raise ValueError("폴더를 찾을 수 없습니다")
        if os.path.normcase(os.path.realpath(path)) != os.path.normcase(str(path)):
            raise ValueError("링크나 접합점이 없는 실제 폴더를 선택하세요")
    except OSError:
        raise ValueError("폴더를 읽을 수 없습니다") from None
    return path


def pattern_text(value):
    text = str(value).strip()
    if not re.fullmatch(r"[^\\/:\"<>|\x00-\x1f\[\]]{1,120}", text) or not text.strip("*?. "):
        raise ValueError("파일 이름 또는 이름이 포함된 패턴(예: conn*.log)을 입력하세요")
    return text


def entries(folder):
    """Regular files directly inside the folder. Links and subfolders are not followed."""
    result = []
    with os.scandir(folder) as items:
        for number, item in enumerate(items):
            if number >= MAX_ENTRIES:
                break
            try:
                info = item.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400:
                result.append(item.name)
    return sorted(result)


def matching(folder, pattern):
    names = [name for name in entries(folder) if fnmatch(name.lower(), pattern.lower())]
    return names[:MAX_FILES], len(names)


def browse(folder, pattern=None):
    path = folder_path(folder)
    try:
        names = entries(path)
    except OSError:
        raise ValueError("폴더를 읽을 수 없습니다") from None
    rows = []
    for name in names[:300]:
        try:
            info = os.stat(path / name)
        except OSError:
            continue
        rows.append(dict(name=name, size=info.st_size, modified=int(info.st_mtime),
                         selected=bool(pattern) and fnmatch(name.lower(), pattern.lower())))
    return dict(folder=str(path), files=rows, total=len(names))


def digest_at(stream, start, length):
    stream.seek(start)
    return sha256(stream.read(length)).hexdigest()


def info_of(path):
    info = os.stat(path)
    return f"{info.st_dev:x}:{info.st_ino:x}", info.st_size, info.st_mtime


def continues(stream, size, row):
    """The bytes already processed are still in this file at the same positions."""
    offset = row["offset"]
    if size < offset:
        return False
    if not offset:
        return True
    length = min(SAMPLE, offset)
    return (digest_at(stream, 0, row["head_length"]) == row["head"]
            and digest_at(stream, offset - length, length) == row["tail"])


def store_file(db, row):
    keys = ("source_id", "name", "identity", "size", "offset", "mtime", "head_length", "head", "tail", "line",
            "state", "rotated_at", "gone")
    if row.get("id"):
        db.execute("UPDATE net_files SET " + ",".join(k + "=?" for k in keys) + " WHERE id=?",
                   [*(row[k] for k in keys), row["id"]])
    else:
        row["id"] = db.execute("INSERT INTO net_files(" + ",".join(keys) + ") VALUES (" + ",".join("?" * len(keys)) + ")",
                               [row[k] for k in keys]).lastrowid


def fresh(source_id, name, identity, mtime):
    return dict(id=None, source_id=source_id, name=name, identity=identity, size=0, offset=0, mtime=mtime,
                head_length=0, head="", tail="", line=0, state="{}", rotated_at=None, gone=0)


def mark(stream, row):
    offset = row["offset"]
    row["head_length"] = min(SAMPLE, offset)
    row["head"] = digest_at(stream, 0, row["head_length"])
    length = min(SAMPLE, offset)
    row["tail"] = digest_at(stream, offset - length, length)


def skip_existing(stream, size, row, kind):
    """Start after the last complete line, but keep a header that later lines need."""
    position = size
    while position > 0:
        start = max(0, position - CHUNK)
        stream.seek(start)
        cut = stream.read(position - start).rfind(b"\n")
        if cut >= 0:
            row["offset"] = start + cut + 1
            break
        position = start
    if not row["offset"]:
        return
    state = {"mtime": int(row["mtime"]) * SECOND}
    if kind in ("winfw", "auth", "dhcp"):
        stream.seek(0)
        for line in stream.read(min(CHUNK, row["offset"])).splitlines()[:60]:
            try:
                parse(kind, line.decode("utf-8-sig").strip(), state, 0)
            except (ValueError, UnicodeError):
                pass
            if "header" in state:
                break
    row["state"] = json.dumps({"header": state["header"]} if "header" in state else {})
    row["line"] = None
    mark(stream, row)


class Collector:
    def __init__(self, store):
        self.store = store

    def scan(self, source, now, *, baseline=False):
        """Match files to saved positions. Returns rows to read and any records known to be lost."""
        folder = folder_path(source["folder"])
        names, total = matching(folder, source["pattern"])
        with self.store.read() as db:
            known = [dict(row) for row in db.execute("SELECT * FROM net_files WHERE source_id=? AND gone=0 ORDER BY id",
                                                     (source["id"],))]
        found = {}
        for name in names:
            try:
                found[name] = info_of(folder / name)
            except OSError:
                continue
        rows, lost, claimed, unknown = [], [], set(), []
        for name, (identity, size, mtime) in found.items():
            row = next((r for r in known if r["identity"] == identity and r["id"] not in claimed), None)
            if row is None:
                unknown.append((name, identity, size, mtime))
                continue
            if size != row["size"] or mtime != row["mtime"] or name != row["name"]:
                with open_shared(folder / name) as stream:
                    same = continues(stream, size, row)
                if not same:
                    unknown.append((name, identity, size, mtime))
                    continue
            if name != row["name"]:
                row["rotated_at"] = now
            claimed.add(row["id"])
            rows.append({**row, "name": name, "size": size, "mtime": mtime})
        moved = [row for row in known if row["id"] not in claimed]
        for name, identity, size, mtime in unknown:
            # A copy of processed bytes (copy-and-truncate, or an editor replacing the file) keeps its position.
            origin = None
            if size:
                with open_shared(folder / name) as stream:
                    origin = next((row for row in moved if row["offset"] and continues(stream, size, row)), None)
            row = fresh(source["id"], name, identity, mtime)
            if origin:
                moved.remove(origin)
                row = {**origin, "name": name, "identity": identity, "mtime": mtime}
                if name != origin["name"]:
                    row["rotated_at"] = now
            elif baseline and size:
                with open_shared(folder / name) as stream:
                    skip_existing(stream, size, row, source["kind"])
            row["size"] = size
            rows.append(row)
        if moved:
            rows.extend(self.renamed(folder, moved, now, {row["name"] for row in rows}))
            kept = {row["id"] for row in rows}
            for row in moved:
                if row["id"] in kept:
                    continue
                rest = row["size"] - row["offset"]
                if rest > 0:
                    lost.append(dict(file=row["name"], bytes=rest))
                rows.append({**row, "gone": 1, "rotated_at": now})
        return folder, rows, lost, total

    @staticmethod
    def renamed(folder, moved, now, used):
        """The same selected file may have a rotated name outside the pattern. Drain it, then let it go."""
        rows = []
        remaining = list(moved)
        for name in entries(folder):
            if not remaining:
                break
            if name in used:
                continue
            try:
                identity, size, mtime = info_of(folder / name)
                same_id = [row for row in remaining if row["identity"] == identity]
                recent = [row for row in remaining if row["offset"] and row not in same_id
                          and size >= row["offset"] and mtime >= row["mtime"] - 2]
                if not same_id and not recent:
                    continue
                with open_shared(folder / name) as stream:
                    row = next((r for r in same_id + recent if continues(stream, size, r)), None)
            except OSError:
                continue
            if row:
                remaining.remove(row)
                rotated = row["rotated_at"] if row["name"] == name and row["rotated_at"] else now
                rows.append({**row, "name": name, "identity": identity, "size": size, "mtime": mtime,
                             "rotated_at": rotated, "gone": int(size == row["offset"] and now - rotated > FOLLOW_SECONDS)})
        return rows

    def baseline(self, source, now):
        _, rows, _, total = self.scan(source, now, baseline=not source["from_start"])
        with self.store.write() as db:
            for row in rows:
                store_file(db, row)
        return total

    def poll(self, source, now=None, *, budget=4 * CHUNK):
        """Read appended lines. Positions, observations and the subjects still to be compared commit together."""
        now = int(now or time.time())
        folder, rows, lost, total = self.scan(source, now)
        result = Counter(files=sum(not r["gone"] for r in rows), skipped_files=max(0, total - MAX_FILES))
        with self.store.write() as db:
            for row in rows:
                store_file(db, row)
            for item in lost:
                alerts.gap(db, source, now, item["file"], f"회전 또는 삭제 전에 읽지 못한 {item['bytes']:,}바이트",
                           "읽지 못한 원본 바이트 1 이상")
        for row in sorted(rows, key=lambda r: (r["rotated_at"] is None, r["mtime"], r["name"])):
            while not row["gone"] and row["size"] > row["offset"] and budget > 0:
                used = self.chunk(source, folder, row, now, result)
                if not used:
                    break
                budget -= used
        result["pending"] = sum(row["size"] - row["offset"] for row in rows if not row["gone"])
        result["backlog"] = int(budget <= 0)
        with self.store.write() as db:
            db.execute("""UPDATE net_sources SET last_poll_at=?, error=?,
                          last_data_at=CASE WHEN ? THEN ? ELSE last_data_at END WHERE id=?""",
                       (now, None if result["files"] else "선택한 이름의 파일이 없습니다", result["bytes"] > 0, now, source["id"]))
        return result

    def chunk(self, source, folder, row, now, result):
        try:
            with open_shared(folder / row["name"]) as stream:
                stream.seek(row["offset"])
                data = stream.read(min(CHUNK, row["size"] - row["offset"]))
                cut = data.rfind(b"\n") + 1
                state = json.loads(row["state"])
                if not cut:
                    if len(data) < MAX_LINE:
                        return 0  # An unfinished line is read again once its newline arrives.
                    state["long"] = not state.get("skip")
                    cut, state["skip"] = len(data), True
                    data = b""
                row = self.commit(source, row, data[:cut], cut, state, stream, now, result)
        except OSError:
            result["unreadable"] += 1
            return 0
        return cut

    def commit(self, source, row, data, used, state, stream, now, result):
        counts, reasons = Counter(), Counter()
        label, nature, sid = source["name"], source["nature"], source["id"]
        state["mtime"] = int(row["mtime"] * SECOND)
        position, line = row["offset"], row["line"]
        links, touched = {}, {}
        with self.store.write() as db:
            directory = assets.Directory(db, label, nature, monitored=True)
            if state.pop("long", False):
                counts["excluded"] += 1
                self.exclude(db, sid, row["name"], line, position, "행 길이 한도 초과", now)
            for raw in data.split(b"\n")[:-1]:
                start = position
                position += len(raw) + 1
                line = None if line is None else line + 1
                if state.pop("skip", False):
                    continue
                try:
                    if len(raw) > MAX_LINE:
                        raise ValueError("행 길이 한도 초과")
                    text = raw.decode("utf-8-sig" if not start else "utf-8").strip()
                    if not text:
                        continue
                    event = parse(source["kind"], text, state, line or 0)
                except UnicodeDecodeError:
                    event, reason = None, "UTF-8 인코딩 오류"
                except ValueError as exc:
                    event, reason = None, str(exc)
                else:
                    reason = None
                    if event is None:
                        counts["ignored"] += 1
                        continue
                if reason is None:
                    status = self.save(db, source, row["name"], line, start, raw, event, state, now, directory, links, touched)
                    if status is None:
                        counts["accepted"] += 1
                        continue
                    if status == "duplicate":
                        counts["duplicates"] += 1
                        continue
                    reason = status
                counts["excluded"] += 1
                reasons[reason] += 1
                if counts["excluded"] <= 200:
                    self.exclude(db, sid, row["name"], line, start, reason, now)
            directory.flush()
            for (src, dst), (first, last, events, answered) in links.items():
                assets.link(db, src, dst, label, nature, first, last, events, answered)
            alerts.news(db, source, directory.news, now)
            # Kept until alerts.evaluate finishes, so stopping in between only delays a comparison.
            db.executemany("INSERT INTO net_pending VALUES (?,?,?,?) ON CONFLICT DO UPDATE SET since=min(since,excluded.since)",
                           [(sid, *subject, since) for subject, since in touched.items()])
            if directory.full:
                alerts.gap(db, source, now, "자산 목록", f"자산 {assets.MAX_ASSETS}대 한도로 새 장비를 추가하지 못했습니다", "자산 수 한도")
            total = counts["accepted"] + counts["excluded"]
            if counts["excluded"] >= 5 and counts["excluded"] * 5 >= total:
                top = ", ".join(f"{reason} {n}건" for reason, n in reasons.most_common(3)) or "행 길이 한도 초과"
                alerts.gap(db, source, now, row["name"], f"{total}행 중 {counts['excluded']}행 제외 ({top})",
                           "한 번에 읽은 묶음에서 제외 5행 이상, 전체의 20% 이상")
            row.update(offset=row["offset"] + used, line=line)
            mark(stream, row)
            state.pop("mtime")
            row["state"] = json.dumps(state)
            store_file(db, row)
            minute = now // 60 * 60
            db.execute("""INSERT INTO net_ingest VALUES (?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET
                          accepted=accepted+excluded.accepted, excluded=net_ingest.excluded+excluded.excluded,
                          duplicates=duplicates+excluded.duplicates, ignored=ignored+excluded.ignored,
                          bytes=bytes+excluded.bytes""",
                       (sid, minute, counts["accepted"], counts["excluded"], counts["duplicates"], counts["ignored"], used))
        result.update(counts)
        result["bytes"] += used
        return row

    @staticmethod
    def exclude(db, source, file, line, position, reason, now):
        db.execute("INSERT INTO net_excluded(source_id,file,line,position,reason,at) VALUES (?,?,?,?,?,?)",
                   (source, file, line, position, reason[:200], now))

    @staticmethod
    def save(db, source, file, line, position, raw, event, state, now, directory, links, touched):
        digest = sha256(raw.strip()).hexdigest()[:32]
        if event.native:
            key = "id:" + event.native
        else:
            # Whole-second logs can legitimately repeat one line, so consecutive copies are numbered.
            state["repeat"] = state.get("repeat", 0) + 1 if state.get("last") == digest else 0
            state["last"] = digest
            key = f"{digest}:{state['repeat']}"
            if source["kind"] == "dhcp":
                key += f":{event.stamp}"
        inserted = db.execute("""INSERT OR IGNORE INTO net_events(source_id,key,digest,received,stamp,kind,action,actor,src,
                dst,port,proto,sent,returned,file,line,position) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (source["id"], key, digest, now, event.stamp, event.kind, event.action, event.actor, event.src, event.dst,
             event.port, event.proto, event.sent, event.received, file, line, position))
        if not inserted.rowcount:
            old = db.execute("SELECT digest FROM net_events WHERE source_id=? AND key=?", (source["id"], key)).fetchone()
            return "duplicate" if old[0] == digest else "서로 다른 내용의 중복 ID"
        number, seconds = inserted.lastrowid, event.stamp // SECOND
        asset = peer = None
        if assets.internal(event.src) or event.mac:
            asset, _ = directory.observe(seconds, event.src, event.mac, event.host)
            if asset:
                db.execute("UPDATE net_events SET asset_id=? WHERE id=?", (asset, number))
        if event.dst and event.action == "allow":
            if not assets.internal(event.dst):
                peer = "external"
            else:
                # A destination counts as a device only when it answered or is already known.
                peer, _ = directory.observe(seconds, event.dst) if event.answered else directory.match(event.dst, None, None, None)
            source_end = asset or (None if assets.internal(event.src) or not event.src else "external")
            if peer and source_end and peer != source_end:
                first, last, events, answered = links.get((source_end, peer), (seconds, seconds, 0, 0))
                links[source_end, peer] = (min(first, seconds), max(last, seconds), events + 1, answered + event.answered)
        subjects = [("auth", event.actor)] if event.kind == "auth" else []
        if event.action == "deny" and event.src:
            subjects.append(("deny", event.src))
        if event.sent is not None or event.received is not None:
            subjects.append(("traffic", asset))
        for subject in subjects:
            if subject[1]:
                touched[subject] = min(event.stamp, touched.get(subject, event.stamp))
        return None
