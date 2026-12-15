from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import sqlite3
import secrets
import tempfile
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Iterator

from ai.embeddings import semantic_search
from ai import verification_policy as policy
from ai.local_verifier import Endpoint, check_local
from ai.verification import verifier
from config.settings import PROJECT_ROOT, get_settings

DEFAULT_MEMORY_FILE = PROJECT_ROOT / "data" / "memories.db"
# Backward-compatible name for external scripts. Runtime operations use the
# configured path returned by ``_memory_file``.
MEMORY_FILE = DEFAULT_MEMORY_FILE
MEMORY_SCHEMA_VERSION = 2
FACT_EXTRACTION_VERSION = 2


def _memory_file() -> Path:
    configured = Path(str(get_settings().memory.file)).expanduser()
    if not configured.is_absolute():
        configured = PROJECT_ROOT / configured
    return configured.resolve()

STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "if", "then", "than", "to", "of", "in",
    "on", "for", "with", "without", "is", "are", "was", "were", "be", "been", "being",
    "i", "me", "my", "mine", "you", "your", "yours", "it", "its", "this", "that", "these",
    "those", "do", "does", "did", "so", "just", "like", "what", "when", "where", "why",
    "how", "can", "could", "would", "should", "will", "about", "last", "thing", "said",
}


_TRANSIENT_IDENTITY_PREFIXES = (
    "tired",
    "sleepy",
    "hungry",
    "thirsty",
    "sick",
    "busy",
    "bored",
    "ready",
    "testing",
    "cold",
    "hot",
    "upset",
    "sad",
    "happy",
    "angry",
    "fine",
    "okay",
    "ok",
)

_META_OR_UNCERTAIN_PREFIXES = (
    "sorry",
    "maybe",
    "perhaps",
    "i think",
    "i guess",
    "i suppose",
    "i don't know",
    "i do not know",
    "i'm not sure",
    "i am not sure",
    "just testing",
    "i'm testing",
    "i am testing",
    "i was just testing",
)

_META_NEGATION_PATTERNS = (
    r"\b(?:it(?:'s| is))\s+not\s+like\s+i\b",
    r"\bnot\s+that\s+i\b",
    r"\bi\s+(?:wouldn't|would not)\s+say\s+i\b",
    r"\bi\s+(?:don't|do not)\s+mean\s+that\s+i\b",
)


@dataclass(frozen=True)
class FactCandidate:
    text: str
    kind: str
    confidence: float
    source_text: str
    explicit: bool = False


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _blank_memory() -> dict[str, Any]:
    return {
        "schema_version": MEMORY_SCHEMA_VERSION,
        "facts": [],
        "turns": [],
    }


def _unique_backup_path(memory_file: Path, label: str) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = memory_file.with_name(
        f"{memory_file.stem}.{label}-{timestamp}{memory_file.suffix}"
    )
    counter = 2
    while candidate.exists():
        candidate = memory_file.with_name(
            f"{memory_file.stem}.{label}-{timestamp}-{counter}{memory_file.suffix}"
        )
        counter += 1
    return candidate


def _migrate_memory(memory: dict[str, Any], memory_file: Path) -> bool:
    """Migrate old facts without silently trusting legacy auto extraction."""

    changed = False
    version = memory.get("schema_version", 1)
    if not isinstance(version, int):
        version = 1

    facts = memory.setdefault("facts", [])
    memory.setdefault("turns", [])

    legacy_auto_facts = [
        fact
        for fact in facts
        if isinstance(fact, dict)
        and fact.get("source") == "auto"
        and not fact.get("extraction_version")
    ]

    if version < MEMORY_SCHEMA_VERSION and legacy_auto_facts:
        backup = _unique_backup_path(memory_file, "pre-memory-safety")
        try:
            shutil.copy2(memory_file, backup)
            print(f"Memory safety backup created: {backup}")
        except OSError:
            pass

    for fact in facts:
        if not isinstance(fact, dict):
            continue

        if fact in legacy_auto_facts:
            fact["status"] = "review"
            fact["review_reason"] = "legacy_unsafe_auto_extraction"
            fact.setdefault("kind", "unknown")
            fact.setdefault("confidence", 0.0)
            changed = True
        else:
            if "status" not in fact:
                fact["status"] = "active"
                changed = True
            if "kind" not in fact:
                fact["kind"] = (
                    "manual" if fact.get("source") == "manual" else "general"
                )
                changed = True
            if "confidence" not in fact:
                fact["confidence"] = (
                    1.0 if fact.get("source") == "manual" else 0.7
                )
                changed = True

    if version != MEMORY_SCHEMA_VERSION:
        memory["schema_version"] = MEMORY_SCHEMA_VERSION
        changed = True

    return changed


class MemoryCategory(str, Enum):
    USER_FACT = "user_fact"
    USER_PREFERENCE = "user_preference"
    AKIRA_OPINION = "akira_opinion"
    SHARED_EVENT = "shared_event"
    RELATIONSHIP_CONTEXT = "relationship_context"
    TEMPORARY_CONTEXT = "temporary_context"


def _category_for(kind: str, text: str) -> MemoryCategory:
    if kind == "preference" or (kind == "manual" and _infer_kind(text) == "preference"):
        return MemoryCategory.USER_PREFERENCE
    return MemoryCategory.USER_FACT


def _default_importance(category: MemoryCategory, source: str, explicit: bool) -> float:
    if explicit:
        return 0.9
    if category == MemoryCategory.TEMPORARY_CONTEXT:
        return 0.25
    return 0.8 if source == "manual" else 0.5


def _bounded_score(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return round(max(0.0, min(1.0, number)), 2) if math.isfinite(number) else default


def _categorize(fact: dict[str, Any]) -> dict[str, Any]:
    if "category" in fact:
        category = MemoryCategory(fact["category"])
    else:
        category = _category_for(fact.get("kind", ""), str(fact.get("text", "")))
    source = fact.get("source", "")
    importance = _default_importance(category, source, fact.get("explicit") or fact.get("origin_explicit"))
    confidence = 0.0 if fact.get("status") == "review" else (1.0 if source == "manual" else 0.7)
    return {
        **fact, "category": category.value,
        "importance": _bounded_score(fact.get("importance"), importance),
        "confidence": _bounded_score(fact.get("confidence"), confidence),
    }


def _insert_fact(db: sqlite3.Connection, fact: Any) -> None:
    text = fact.get("text") if isinstance(fact, dict) else None
    if isinstance(fact, dict):
        fact = _categorize(fact)
    key = _normalize(text) if isinstance(text, str) else None
    db.execute("INSERT INTO facts (lookup_key, record) VALUES (?, ?)", (key, json.dumps(fact)))


def _replace_memory(db: sqlite3.Connection, memory: dict[str, Any]) -> None:
    db.execute("DELETE FROM facts")
    db.execute("DELETE FROM turns")
    for fact in memory.get("facts", []):
        _insert_fact(db, fact)
    db.executemany("INSERT INTO turns (record) VALUES (?)", (
        (json.dumps(turn),) for turn in memory.get("turns", [])
    ))
    metadata = {k: v for k, v in memory.items() if k not in ("facts", "turns")}
    metadata["schema_version"] = MEMORY_SCHEMA_VERSION
    db.execute("DELETE FROM memory_metadata")
    db.execute("INSERT INTO memory_metadata VALUES (?)", (json.dumps(metadata),))


def _initialize_store(db: sqlite3.Connection, legacy: Path) -> None:
    memory = _blank_memory()
    try:
        with legacy.open(encoding="utf-8-sig") as stream:
            memory = json.load(stream)
    except FileNotFoundError:
        pass
    if not isinstance(memory, dict) or any(
        not isinstance(memory.get(key, []), list) for key in ("facts", "turns")
    ):
        raise ValueError(f"Invalid legacy memory structure in {legacy}")
    _migrate_memory(memory, legacy)
    db.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY, lookup_key TEXT, record TEXT NOT NULL)")
    db.execute("CREATE INDEX facts_lookup ON facts (lookup_key)")
    db.execute("CREATE TABLE turns (id INTEGER PRIMARY KEY, record TEXT NOT NULL)")
    db.execute("CREATE TABLE memory_metadata (record TEXT NOT NULL)")
    _replace_memory(db, memory)


def _create_search_index(db: sqlite3.Connection) -> None:
    """Backfill active facts and keep the index in the same transaction as edits."""
    db.execute("CREATE VIRTUAL TABLE memory_fts USING fts5(text, tokenize='porter unicode61')")
    db.execute("""
        INSERT INTO memory_fts(rowid, text)
        SELECT id, json_extract(record, '$.text') FROM facts
        WHERE coalesce(json_extract(record, '$.status'), 'active') = 'active'
    """)
    for event in ("INSERT", "UPDATE", "DELETE"):
        statements = []
        if event != "INSERT":
            statements.append("DELETE FROM memory_fts WHERE rowid = old.id;")
        if event != "DELETE":
            statements.append("""
                INSERT INTO memory_fts(rowid, text)
                SELECT new.id, json_extract(new.record, '$.text')
                WHERE coalesce(json_extract(new.record, '$.status'), 'active') = 'active';
            """)
        db.execute(f"CREATE TRIGGER memory_fts_{event} AFTER {event} ON facts "
                   f"BEGIN {' '.join(statements)} END")


@contextmanager
def _memory_db(*, write: bool = False, verification: bool = False) -> Iterator[sqlite3.Connection]:
    configured = _memory_file()
    if configured.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
        database, legacy = configured, configured.with_suffix(".json")
    else:
        legacy = configured
        database = (legacy.with_suffix(".db") if legacy.suffix.lower() == ".json"
                    else Path(str(legacy) + ".db"))
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database, timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        has_fts = db.execute("SELECT 1 FROM pragma_module_list WHERE name='fts5'").fetchone()
        target_version = 3 if has_fts else 2
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if not has_fts and write and version == 3:
            # An older SQLite build cannot execute triggers referencing FTS5.
            for event in ("INSERT", "UPDATE", "DELETE"):
                db.execute(f"DROP TRIGGER IF EXISTS memory_fts_{event}")
            db.execute("PRAGMA user_version = 2")
        if version < target_version:
            if not write:
                # Release the read lock before competing to perform the import.
                db.rollback()
                db.execute("BEGIN IMMEDIATE")
            if not _store_exists(db):
                _initialize_store(db, legacy)
            if db.execute("PRAGMA user_version").fetchone()[0] < 2:
                for row_id, record in db.execute("SELECT id, record FROM facts").fetchall():
                    fact = json.loads(record)
                    if isinstance(fact, dict):
                        db.execute("UPDATE facts SET record = ? WHERE id = ?",
                                   (json.dumps(_categorize(fact)), row_id))
                db.execute("PRAGMA user_version = 2")
            if has_fts and db.execute("PRAGMA user_version").fetchone()[0] < 3:
                for event in ("INSERT", "UPDATE", "DELETE"):
                    db.execute(f"DROP TRIGGER IF EXISTS memory_fts_{event}")
                db.execute("DROP TABLE IF EXISTS memory_fts")
                _create_search_index(db)
                db.execute("PRAGMA user_version = 3")
        # A foreground mutation invalidates any in-flight snapshot atomically,
        # even from another Akira process sharing the same database.
        if write:
            db.execute("CREATE TABLE IF NOT EXISTS verification_guard (ticket TEXT)")
            if not verification:
                db.execute("DELETE FROM verification_guard")
        yield db


def _store_exists(db: sqlite3.Connection) -> bool:
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_metadata'"
    ).fetchone() is not None


def opener_facts() -> list[dict[str, Any]]:
    """Read only recent eligible categories, never raw conversation turns."""
    with _memory_db() as db:
        return [json.loads(row[0]) for row in db.execute("""
            SELECT record FROM facts
            WHERE json_extract(record, '$.status') = 'active'
              AND (json_extract(record, '$.category') IN ('user_preference', 'akira_opinion')
                   OR (json_extract(record, '$.category') = 'user_fact'
                       AND json_extract(record, '$.text') LIKE 'My favo%'))
            ORDER BY json_extract(record, '$.last_seen') DESC, id DESC LIMIT 64
        """)]


def load_memory() -> dict[str, Any]:
    with _memory_db() as db:
        memory = json.loads(db.execute("SELECT record FROM memory_metadata").fetchone()[0])
        for table in ("facts", "turns"):
            memory[table] = [json.loads(row[0]) for row in db.execute(
                f"SELECT record FROM {table} ORDER BY id"
            )]
        return memory


def save_memory(memory: dict[str, Any]) -> None:
    with _memory_db(write=True) as db:
        _replace_memory(db, memory)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _keywords(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z0-9_']+", text.lower())
    return {w for w in words if len(w) >= 3 and w not in STOPWORDS}


def _score(query: str, text: str) -> int:
    query_words = _keywords(query)
    text_words = _keywords(text)
    if not query_words or not text_words:
        return 0
    return len(query_words & text_words)


def _fact_entry(
    text: str,
    *,
    source: str,
    kind: str,
    confidence: float,
    source_text: str | None = None,
) -> dict[str, Any]:
    now = _now()
    entry: dict[str, Any] = {
        "text": text,
        "source": source,
        "kind": kind,
        "confidence": round(max(0.0, min(1.0, float(confidence))), 2),
        "status": "active",
        "created_at": now,
        "last_seen": now,
        "times_seen": 1,
    }
    entry["origin_source"] = source
    entry["origin_text"] = source_text or text
    if source == "auto":
        entry["extraction_version"] = FACT_EXTRACTION_VERSION
    if source_text:
        entry["source_text"] = source_text
    return entry


def _conflict_key(text: str) -> tuple[str, str] | None:
    """Recognize single-valued statements and opposite likes about one subject."""
    text = _normalize(_clean_fact_text(text)).replace("favourite", "favorite")
    single = re.fullmatch(
        r"(?:the )?(codeword|my favorite color|my name|my birthday|my timezone|my time zone)"
        r" is (?:now )?(.+)", text
    )
    if single:
        field, value = single.groups()
        if re.search(r"\b(?:not|maybe|if|or|and|unless|when|probably)\b", value):
            return None
        return field.replace("time zone", "timezone"), value
    preference = re.fullmatch(r"i (like|dislike|don't like|do not like) (.+)", text)
    if preference:
        verb, subject = preference.groups()
        return "like " + subject, "yes" if verb == "like" else "no"
    return None


def _supersede_conflicts(
    db: sqlite3.Connection, text: str, category: MemoryCategory
) -> None:
    if category not in (MemoryCategory.USER_FACT, MemoryCategory.USER_PREFERENCE):
        return
    incoming = _conflict_key(text)
    if incoming is None:
        return
    rows = db.execute(
        "SELECT id, record FROM facts WHERE json_extract(record, '$.category') = ? "
        "AND coalesce(json_extract(record, '$.status'), 'active') = 'active'",
        (category.value,),
    ).fetchall()
    for row_id, record in rows:
        fact = json.loads(record)
        previous = _conflict_key(str(fact.get("text", "")))
        if previous and previous[0] == incoming[0] and previous[1] != incoming[1]:
            fact.update(status="superseded", superseded_by=text, superseded_at=_now())
            db.execute("UPDATE facts SET record = ? WHERE id = ?", (json.dumps(fact), row_id))


def _store_fact(
    db: sqlite3.Connection,
    fact_text: str,
    *,
    source: str,
    kind: str,
    confidence: float,
    source_text: str | None = None,
    category: MemoryCategory | None = None,
    explicit: bool = False,
) -> bool:
    normalized = _normalize(fact_text)
    category = _category_for(kind, fact_text) if category is None else MemoryCategory(category)
    row = db.execute(
        "SELECT id, record FROM facts WHERE lookup_key = ? "
        "AND json_extract(record, '$.category') = ? ORDER BY id LIMIT 1", (normalized, category.value)
    ).fetchone()
    if row:
        fact = json.loads(row[1])
        if fact.get("status") in ("rejected", "review", "forgotten") and source == "auto" and not explicit:
            return False
        _supersede_conflicts(db, fact_text, category)
        fact["importance"] = max(fact["importance"], _default_importance(category, source, explicit))
        fact["explicit"] = explicit
        fact["last_seen"] = _now()
        fact["times_seen"] = int(fact.get("times_seen", 1)) + 1
        fact.update(
            {
                "source": source,
                "kind": kind,
                "confidence": round(
                    max(0.0, min(1.0, float(confidence))), 2
                ),
                "status": "active",
            }
        )
        fact.pop("review_reason", None)
        fact.pop("forgotten_at", None)
        fact.pop("superseded_by", None)
        fact.pop("superseded_at", None)
        if source == "auto":
            fact["extraction_version"] = FACT_EXTRACTION_VERSION
        if source_text:
            fact["source_text"] = source_text
        db.execute("UPDATE facts SET record = ? WHERE id = ?", (json.dumps(fact), row[0]))
        return False

    _supersede_conflicts(db, fact_text, category)
    _insert_fact(
        db,
        {**_fact_entry(
            fact_text,
            source=source,
            kind=kind,
            confidence=confidence,
            source_text=source_text,
        ), "category": category.value, "origin_explicit": explicit, "explicit": explicit}
    )
    return True


def _dedupe_fact(memory: dict[str, Any], fact_text: str) -> bool:
    """Backward-compatible exact dedupe helper."""

    normalized = _normalize(fact_text)
    for fact in memory.get("facts", []):
        if (
            isinstance(fact, dict)
            and _normalize(fact.get("text", "")) == normalized
        ):
            fact["last_seen"] = _now()
            fact["times_seen"] = int(fact.get("times_seen", 1)) + 1
            return True
    return False


def add_fact(text: str, source: str = "manual", *, category: MemoryCategory | None = None) -> None:
    """Store a long-term fact/preference about the user or Akira's setup."""

    text = _clean_fact_text(text)
    if not text:
        return

    with _memory_db(write=True) as db:
        _store_fact(
            db, text, source=source, category=category,
            kind="manual" if source == "manual" else "general",
            confidence=1.0 if source == "manual" else 0.8,
            source_text=text,
        )
        _trim_facts(db)


def review_token(fact: dict[str, Any]) -> str:
    """Identify the pending snapshot the user actually saw."""
    return hashlib.sha256(json.dumps(fact, sort_keys=True).encode()).hexdigest()


def _matches_memory(turn: dict[str, Any], text: str) -> bool:
    user = turn.get("user", "")
    assistant = turn.get("assistant", "")
    if text and any(re.search(r"(?<!\w)" + re.escape(text) + r"(?!\w)", _normalize(value))
                    for value in (user, assistant)):
        return True
    if any(_normalize(item.text) == text for item in _extract_fact_records(user)):
        return True
    return any(_normalize(candidate) == text
               for candidate, _, _ in _conversation_candidates(user, assistant))


def manage_memory(token: str, action: str) -> None:
    with _memory_db(write=True) as db:
        for row_id, record in db.execute("SELECT id, record FROM facts"):
            fact = json.loads(record)
            if not isinstance(fact, dict) or review_token(fact) != token:
                continue
            status = fact.get("status", "active")
            if action == "delete":
                text = _normalize(fact["text"])
                for turn_id, raw in db.execute("SELECT id, record FROM turns").fetchall():
                    turn = json.loads(raw)
                    if isinstance(turn, dict) and _matches_memory(turn, text):
                        db.execute("DELETE FROM turns WHERE id = ?", (turn_id,))
                db.execute(
                    "UPDATE facts SET record = json_remove(record, '$.superseded_by') "
                    "WHERE json_extract(record, '$.superseded_by') = ? "
                    "AND json_extract(record, '$.category') = ?",
                    (fact["text"], fact["category"]),
                )
                db.execute("DELETE FROM facts WHERE id = ?", (row_id,))
                return
            if action == "forget" and status == "active":
                fact.update(status="forgotten", forgotten_at=_now())
            elif action == "restore" and status == "forgotten":
                _supersede_conflicts(db, fact["text"], MemoryCategory(fact["category"]))
                fact["status"] = "active"
                fact.pop("forgotten_at", None)
            else:
                break
            db.execute("UPDATE facts SET record = ? WHERE id = ?", (json.dumps(fact), row_id))
            return
    raise KeyError("This memory has changed. Refresh the page.")


def export_memory() -> Path:
    snapshot = load_memory()
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=_memory_file().parent,
        prefix=datetime.now().strftime("akira-memory-%Y%m%d-%H%M%S-"),
        suffix=".json", delete=False,
    ) as output:
        path = Path(output.name)
        try:
            json.dump(snapshot, output, indent=2, ensure_ascii=False)
            output.flush()
        except Exception:
            output.close()
            path.unlink(missing_ok=True)
            raise
    return path


def review_memory(token: str, *, approve: bool, wording: str | None = None) -> str:
    with _memory_db(write=True) as db:
        rows = db.execute(
            "SELECT id, record FROM facts WHERE json_extract(record, '$.status') = 'review'"
        )
        for row_id, record in rows:
            fact = json.loads(record)
            if review_token(fact) != token:
                continue
            fact["reviewed_at"] = _now()
            fact["status"] = "active" if approve else "rejected"
            if approve:
                if wording is not None and wording.strip() != fact["text"]:
                    text = wording.strip()
                    if not 1 <= len(text) <= 220:
                        raise ValueError("Enter 1 to 220 characters.")
                    if db.execute(
                        "SELECT id FROM facts WHERE lookup_key=? AND id!=? "
                        "AND json_extract(record,'$.category')=?", (_normalize(text), row_id, fact["category"])
                    ).fetchone():
                        raise ValueError("Another record already has that wording.")
                    fact.update(text=text, source="manual", source_text=text)
                    db.execute("UPDATE facts SET lookup_key=? WHERE id=?", (_normalize(text), row_id))
                _supersede_conflicts(db, fact["text"], MemoryCategory(fact["category"]))
                fact.pop("review_reason", None)
                fact["importance"] = max(fact["importance"], 0.8)
            db.execute("UPDATE facts SET record = ? WHERE id = ?", (json.dumps(fact), row_id))
            return fact["status"]
    raise KeyError("This suggestion has changed. Refresh the page.")


def list_opinions() -> list[str]:
    return [fact["text"] for fact in load_memory()["facts"]
            if isinstance(fact, dict) and fact.get("category") == MemoryCategory.AKIRA_OPINION
            and fact.get("status", "active") == "active"]


def save_opinion(text: str, previous_text: str | None = None) -> str:
    """Create an opinion or replace its current wording in one transaction."""
    text = text.strip()
    if not text:
        raise ValueError("An opinion needs text.")
    category = MemoryCategory.AKIRA_OPINION
    with _memory_db(write=True) as db:
        match = (" FROM facts WHERE lookup_key = ? AND json_extract(record, '$.category') = ? "
                 "AND COALESCE(json_extract(record, '$.status'), 'active') = 'active'")
        if previous_text is None:
            existing = db.execute("SELECT record" + match, (_normalize(text), category)).fetchone()
            if existing:
                return json.loads(existing[0])["text"]
            _store_fact(db, text, source="manual", kind="opinion", confidence=1.0, category=category)
            return text
        row = db.execute("SELECT id, record" + match, (_normalize(previous_text), category)).fetchone()
        if row is None or json.loads(row[1])["text"] != previous_text:
            raise KeyError("The opinion has changed or no longer exists.")
        conflict = db.execute("SELECT id" + match + " AND id != ?",
                              (_normalize(text), category, row[0])).fetchone()
        if conflict:
            raise ValueError("Another opinion already has that wording.")
        fact = json.loads(row[1])
        fact.update(text=text, source="manual", source_text=text, last_seen=_now(), confidence=1.0,
                    importance=max(fact["importance"], _default_importance(category, "manual", False)))
        db.execute("UPDATE facts SET lookup_key = ?, record = ? WHERE id = ?",
                   (_normalize(text), json.dumps(fact), row[0]))
    return text


def _trim_facts(db: sqlite3.Connection) -> None:
    db.execute(
        "DELETE FROM facts WHERE id IN (SELECT id FROM facts "
        "WHERE json_extract(record, '$.category') IS NOT 'akira_opinion' "
        "AND json_extract(record, '$.review_reason') IS NOT 'conversation_candidate' "
        "ORDER BY id DESC LIMIT -1 OFFSET ?)",
        (max(0, int(get_settings().memory.max_facts)),),
    )


def _split_statements(text: str) -> list[str]:
    return [
        part.strip()
        for part in re.split(r"(?<=[.!?])\s+|[\r\n]+", text.strip())
        if part.strip()
    ]


def _clean_fact_text(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip(" \t\r\n.,;:!?")
    return cleaned


def _contains_meta_negation(text: str) -> bool:
    return any(
        re.search(pattern, text, flags=re.IGNORECASE)
        for pattern in _META_NEGATION_PATTERNS
    )


def _is_transient_identity(statement: str) -> bool:
    match = re.match(
        r"^(?:i am|i'm)\s+(.+)$", statement, flags=re.IGNORECASE
    )
    if not match:
        return False
    complement = match.group(1).strip().lower()
    return complement.startswith(_TRANSIENT_IDENTITY_PREFIXES)


def _normalize_codeword(statement: str) -> str | None:
    match = re.match(
        r"^(?:the\s+)?(?:code\s*word|codeword|safe\s+word|keyword)"
        r"\s*(?:is|=|:)?\s+(.+)$",
        statement,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    value = _clean_fact_text(match.group(1))
    if not value:
        return None
    return f"The codeword is {value}"


def _infer_kind(statement: str) -> str:
    lowered = statement.lower()
    if _normalize_codeword(statement):
        return "reference"
    if re.match(
        r"^(?:i\s+(?:like|love|hate|prefer|enjoy|dislike)|"
        r"i\s+(?:don't|do not)\s+like)\b",
        lowered,
    ):
        return "preference"
    if re.match(
        r"^(?:i\s+(?:want|plan|hope|intend|need)\s+to|my\s+goal\s+is)\b",
        lowered,
    ):
        return "goal"
    if re.match(
        r"^(?:i\s+(?:use|own|have|run|work on|am working on)|"
        r"my\s+.+\s+(?:is|are))\b",
        lowered,
    ):
        return "setup"
    if re.match(
        r"^(?:i am|i'm|call me|my name is|i live in|i'm from|i am from)\b",
        lowered,
    ):
        return "identity"
    if lowered.startswith("akira "):
        return "akira"
    return "general"


def _is_recall_question(statement: str) -> bool:
    # Voice transcripts often lack terminal punctuation.
    return bool(re.match(
        r"^(?:please\s+)?(?:(?:do|did|can)\s+you\s+)?remember\b"
        r"(?:\s+(?:when|what|where|who|why|how|whether|if)\b|[^.!?]*\?)",
        statement.strip(), re.I,
    ))


def _explicit_memory_payload(statement: str) -> str | None:
    if "?" in statement or _is_recall_question(statement):
        return None
    match = re.match(
        r"^(?:please\s+)?(?:remember|keep\s+in\s+mind)"
        r"(?:\s+that)?\s*[:,-]?\s*(.+)$",
        statement,
        flags=re.IGNORECASE,
    )
    if not match:
        match = re.match(
            r"^(?:please\s+)?(?:don't|do\s+not)\s+forget"
            r"(?:\s+that)?\s*[:,-]?\s*(.+)$",
            statement,
            flags=re.IGNORECASE,
        )
    if not match:
        return None
    return _clean_fact_text(match.group(1))


def _automatic_candidate(statement: str) -> FactCandidate | None:
    cleaned = _clean_fact_text(statement)
    lowered = cleaned.lower()
    if not cleaned or len(cleaned) < 8 or len(cleaned) > 220:
        return None
    if "?" in statement:
        return None
    if lowered.startswith(_META_OR_UNCERTAIN_PREFIXES):
        return None
    if _contains_meta_negation(cleaned):
        return None
    if _is_transient_identity(cleaned):
        return None

    codeword = _normalize_codeword(cleaned)
    if codeword:
        return FactCandidate(
            text=codeword,
            kind="reference",
            confidence=0.95,
            source_text=cleaned,
        )

    stable_patterns = (
        r"^(?:my|our)\s+[^.!?]{1,80}\s+(?:is|are|was|were)\s+[^.!?]{1,140}$",
        r"^call\s+me\s+[^.!?]{1,80}$",
        r"^(?:i\s+am|i'm)\s+[^.!?]{1,160}$",
        r"^i\s+(?:like|love|hate|prefer|enjoy|dislike|use|own|have|run|"
        r"usually|always|never|study|major\s+in|live\s+in|work\s+on|"
        r"am\s+working\s+on|want\s+to|plan\s+to|hope\s+to|"
        r"intend\s+to|need\s+to)\s+[^.!?]{1,180}$",
        r"^i\s+(?:don't|do\s+not)\s+(?:like|want|use|have|prefer|enjoy)"
        r"\s+[^.!?]{1,180}$",
        r"^akira\s+(?:is|should|will|can|uses|has|needs)\s+[^.!?]{1,180}$",
    )
    if not any(
        re.match(pattern, cleaned, flags=re.IGNORECASE)
        for pattern in stable_patterns
    ):
        return None

    return FactCandidate(
        text=cleaned,
        kind=_infer_kind(cleaned),
        confidence=0.78,
        source_text=cleaned,
    )


def _extract_fact_records(user_text: str) -> list[FactCandidate]:
    """Extract conservative, auditable memory candidates."""

    records: list[FactCandidate] = []
    seen: set[str] = set()

    for statement in _split_statements(user_text):
        explicit = _explicit_memory_payload(statement)
        if explicit:
            normalized_codeword = _normalize_codeword(explicit)
            fact_text = normalized_codeword or explicit
            if 8 <= len(fact_text) <= 220:
                key = _normalize(fact_text)
                if key not in seen:
                    seen.add(key)
                    records.append(
                        FactCandidate(
                            text=fact_text,
                            kind=_infer_kind(fact_text),
                            confidence=1.0,
                            source_text=_clean_fact_text(statement),
                            explicit=True,
                        )
                    )
            continue

        candidate = _automatic_candidate(statement)
        if candidate:
            key = _normalize(candidate.text)
            if key not in seen:
                seen.add(key)
                records.append(candidate)

    return records


def _extract_fact_candidates(user_text: str) -> list[str]:
    """Backward-compatible text-only view of safe extraction candidates."""

    return [candidate.text for candidate in _extract_fact_records(user_text)]


def _favorite_answer(question: str, reply: str) -> str | None:
    """Interpret a short answer only when the question supplies the subject."""
    match = re.fullmatch(
        r"what(?:['’]s| is) your favou?rite (animal|color|colour|game|food|song|movie|book)"
        r"(?:,?\s+(?:and\s+)?why|\?\s*(?:and\s+)?why)?[?!.]*",
        question.strip(), re.I,
    )
    if not match:
        return None
    reply = re.sub(r"[*_]+", "", reply).strip()
    reply = re.sub(r"^(?:oh|ooh|hmm|well|honestly)[,! .]+", "", reply, flags=re.I)
    first = _split_statements(reply)
    if not first or "?" in first[0]:
        return None
    answer = re.split(r"\s*(?:[,!]|[—–]|\bbecause\b)", first[0], maxsplit=1, flags=re.I)[0]
    answer = answer.strip(" .")
    answer = re.sub(
        r"^(?:definitely |i(?:['’]d| would) (?:have to )?(?:say|pick|choose|go with) |it['’]s )",
        "", answer, flags=re.I,
    )
    answer = re.sub(r"[^\w]+$", "", answer).strip()
    if re.search(r"\b(?:good question|great question|hard to say|not sure|that depends|let me think)\b", answer, re.I):
        return None
    if not re.fullmatch(r"[\w-]+(?: [\w-]+){0,3}", answer):
        return None
    if re.search(r"\b(?:i|my|you|your|no|none|maybe|perhaps|probably|unsure|depends|unknown|sure|if|could|might|would|or|today|currently)\b", answer, re.I):
        return None
    return f"My favorite {match[1].lower()} is {answer}"


def _conversation_candidates(user_text: str, assistant_text: str):
    """Suggest durable shared experiences and first-person assistant preferences."""
    if policy.RECALL.search(user_text) or policy.UNSAFE.search(user_text):
        return
    answer = None if policy.UNSAFE.search(assistant_text) else _favorite_answer(user_text, assistant_text)
    if answer:
        yield answer, MemoryCategory.AKIRA_OPINION, "Akira reply"
    for speaker, message in (("user", user_text), ("assistant", assistant_text)):
        if policy.UNSAFE.search(message):
            continue
        for statement in _split_statements(message):
            text = _clean_fact_text(statement.strip('“”" *'))
            if not 8 <= len(text) <= 220 or "?" in statement:
                continue
            if re.search(r"\b(?:if|maybe|perhaps|probably|might|would|could|today|currently)\b", text, re.I):
                continue
            if (speaker == "user" and re.fullmatch(r"i adore [\w' -]+", text, re.I)
                    and "?" not in user_text and not policy.PRIVATE.search(user_text)):
                yield text, MemoryCategory.USER_PREFERENCE, "user conversation"
            elif speaker == "user" and re.match(
                r"^we (?:built|finished|played|completed|watched|visited) .+ together$", text, re.I
            ):
                yield text, MemoryCategory.SHARED_EVENT, "user conversation"
            elif speaker == "assistant" and re.match(
                r"^(?:my favou?rite [\w -]+ is|i (?:like|love|prefer|enjoy|dislike|hate)) .+", text, re.I
            ):
                yield text, MemoryCategory.AKIRA_OPINION, "Akira reply"


def _record_candidates(db, candidates, assistant_text):
    added = []
    for text, category, source in candidates:
        key = policy.identity(text)
        conflict = False
        duplicate = False
        for raw, in db.execute(
            "SELECT record FROM facts WHERE json_extract(record, '$.category') = ?", (category.value,)
        ):
            prior = json.loads(raw)
            previous = policy.identity(prior["text"])
            if previous == key:
                duplicate = True
                break
            if key[0] != "literal" and key[0] == previous[0] and prior.get("status") == "active":
                conflict = True
        if duplicate:
            continue
        fact = _fact_entry(
            text, source=source, kind=category.value, confidence=0.6,
            source_text=assistant_text[:500] if category == MemoryCategory.AKIRA_OPINION else text
        )
        fact.update(category=category.value, status="review", review_reason="conversation_candidate",
                    conflict=conflict, speaker="assistant" if category == MemoryCategory.AKIRA_OPINION else "user")
        _insert_fact(db, fact)
        added.append(_categorize(fact))
    return added


def _apply_verified(ticket, result, current, user, assistant, added):
    text = policy.supported_text(result, user, assistant) if result else None
    if not current():
        return "Discarded stale check."
    with _memory_db(write=True, verification=True) as db:
        if not current() or not db.execute(
            "DELETE FROM verification_guard WHERE ticket = ?", (ticket,)
        ).rowcount:
            return "Memory changed. Discarded check."
        category = result.category if text else None
        conflict = False
        match = None
        if text:
            key = policy.identity(text)
            for row_id, raw in db.execute(
                "SELECT id, record FROM facts WHERE json_extract(record, '$.category') = ?", (category,)
            ):
                record = json.loads(raw)
                existing = policy.identity(record["text"])
                if existing == key:
                    if record not in added:
                        return "Already recorded."
                    match = row_id, record
                elif key[0] != "literal" and existing[0] == key[0] and record.get("status") == "active":
                    conflict = True
        if not current():
            return "Discarded stale check."
        if not text:
            for fact in added:
                updated = dict(fact, verification="Unconfirmed by local model")
                db.execute("UPDATE facts SET record=? WHERE lookup_key=? AND "
                           "json_extract(record, '$.category')=? AND json_extract(record, '$.status')='review'",
                           (json.dumps(updated), _normalize(fact["text"]), fact["category"]))
            return "No supported suggestion."
        if match:
            row_id, fact = match
        else:
            # One rule suggestion for this speaker is enough. Avoid creating
            # a second entry if the verifier used different wording.
            if any(f["category"] == category for f in added):
                return "Kept the original suggestion for review."
            fact = _fact_entry(text, source="local model", kind=category, confidence=0.6,
                               source_text=result.evidence)
            fact.update(category=category, status="review", review_reason="conversation_candidate")
        fact.update(verification="Supported by quoted text", speaker=result.speaker,
                    evidence=result.evidence, conflict=conflict)
        if match:
            db.execute("UPDATE facts SET record = ? WHERE id = ?", (json.dumps(fact), row_id))
        else:
            _insert_fact(db, fact)
        return "Suggestion ready for review."


def remember_turn(user_text: str, assistant_text: str, *, endpoint: Endpoint | None = None) -> None:
    """Persist a completed turn and promote only safe memory candidates."""

    user_text = user_text.strip()
    assistant_text = assistant_text.strip()
    if not user_text and not assistant_text:
        return

    with _memory_db(write=True) as db:
        turn = {"time": _now(), "user": user_text, "assistant": assistant_text}
        records = _extract_fact_records(user_text)
        manual = any(record.explicit for record in records)
        risky = not manual and bool(policy.RECALL.search(user_text) or policy.UNSAFE.search(user_text))
        candidates = list(_conversation_candidates(user_text, assistant_text))
        check = (endpoint is not None and get_settings().memory.live_verification
                 and not manual and not records and policy.eligible(user_text, assistant_text))
        if check and db.execute(
            "SELECT 1 FROM turns WHERE json_extract(record, '$.user')=? "
            "AND json_extract(record, '$.assistant')=? LIMIT 1", (user_text, assistant_text)
        ).fetchone():
            check = False
            turn["withheld"] = True
        if check or risky or (not manual and policy.UNSAFE.search(assistant_text)):
            turn["withheld"] = True
        db.execute("INSERT INTO turns (record) VALUES (?)", (json.dumps(turn),))
        db.execute(
            "DELETE FROM turns WHERE id IN (SELECT id FROM turns ORDER BY id DESC LIMIT -1 OFFSET ?)",
            (max(0, int(get_settings().memory.max_turns)),),
        )
        for candidate in records:
            if risky and candidate.kind != "reference":
                continue
            _store_fact(
                db, candidate.text, source="auto", kind=candidate.kind,
                confidence=candidate.confidence, source_text=candidate.source_text, explicit=candidate.explicit,
            )
        _trim_facts(db)
        added = _record_candidates(db, candidates, assistant_text)
        if check and (not candidates or added):
            ticket = secrets.token_hex(16)
            db.execute("INSERT INTO verification_guard VALUES (?)", (ticket,))
        else:
            ticket = None
        db.execute(
            "DELETE FROM facts WHERE id IN (SELECT id FROM facts "
            "WHERE json_extract(record, '$.review_reason') = 'conversation_candidate' "
            "ORDER BY id DESC LIMIT -1 OFFSET ?)",
            (get_settings().memory.max_facts,),
        )

    if ticket:
        verifier.schedule(
            lambda token: check_local(endpoint, user_text, assistant_text, token),
            lambda result, current: _apply_verified(ticket, result, current, user_text, assistant_text, added),
        )


def _retrieve_facts(
    db: sqlite3.Connection, query: str, limit: int, *, matches_only: bool = False
) -> list[dict[str, Any]]:
    if not limit:
        return []
    # Quote individual words so punctuation and FTS operators are always literal.
    words = dict.fromkeys(word for word in re.findall(r"[^\W_]+", query.lower())
                          if len(word) >= 2 and word not in STOPWORDS)
    expression = " OR ".join(f'"{word}"' for word in list(words)[:64])
    if expression and db.execute("SELECT 1 FROM pragma_module_list WHERE name='fts5'").fetchone():
        rows = db.execute("""
            SELECT facts.record FROM memory_fts JOIN facts ON facts.id = memory_fts.rowid
            WHERE memory_fts MATCH ?
              AND coalesce(json_extract(facts.record, '$.status'), 'active') = 'active'
            ORDER BY rank, json_extract(record, '$.importance') DESC,
                     json_extract(record, '$.confidence') DESC,
                     json_extract(record, '$.last_seen') DESC, facts.id
            LIMIT ?
        """, (expression, limit)).fetchall()
        if rows or matches_only:
            return [json.loads(row[0]) for row in rows]

    # Preserve general recall for conversational prompts with no lexical hits.
    rows = db.execute("""
        SELECT record FROM facts
        WHERE coalesce(json_extract(record, '$.status'), 'active') = 'active'
    """)
    facts = [json.loads(row[0]) for row in rows]
    if matches_only:
        facts = [fact for fact in facts if isinstance(fact, dict) and _score(query, fact.get("text", ""))]
    return sorted(
        (fact for fact in facts if isinstance(fact, dict)),
        key=lambda fact: (_score(query, fact.get("text", "")), fact["importance"],
                          fact["confidence"], fact.get("last_seen", "")),
        reverse=True,
    )[:limit]


def _fuse_rankings(
    lexical: list[dict[str, Any]], semantic: list[dict[str, Any]], limit: int
) -> list[dict[str, Any]]:
    """Use reciprocal rank fusion so BM25 and cosine scores need no shared scale."""
    scores: dict[tuple[str, str], float] = {}
    records: dict[tuple[str, str], dict[str, Any]] = {}
    for ranking in (lexical, semantic):
        seen = set()
        for rank, fact in enumerate(ranking, start=1):
            key = (fact["category"], _normalize(fact["text"]))
            if key in seen:
                continue
            seen.add(key)
            records[key] = fact
            scores[key] = scores.get(key, 0.0) + 1.0 / (10 + rank)

    ordered = sorted(
        records,
        key=lambda key: (scores[key], records[key]["importance"], records[key]["confidence"],
                         records[key].get("last_seen", "")),
        reverse=True,
    )
    return [records[key] for key in ordered[:limit]]


def build_memory_context(
    user_text: str,
    recent_turns: int | None = None,
    relevant_limit: int | None = None,
) -> str:
    """Return a compact memory block to inject into the LLM prompt."""
    settings = get_settings().memory
    recent_turns = max(0, int(settings.recent_turns if recent_turns is None else recent_turns))
    relevant_limit = max(0, int(settings.relevant_limit if relevant_limit is None else relevant_limit))
    candidate_limit = 2 * relevant_limit
    semantic_facts = []
    if relevant_limit and getattr(settings, "embeddings_enabled", False) and settings.embedding_model.strip():
        with _memory_db() as db:
            records = db.execute("""
                SELECT record FROM facts WHERE json_type(record, '$.text') = 'text'
                AND coalesce(json_extract(record, '$.status'), 'active') = 'active'
            """)
            active = [json.loads(row[0]) for row in records]
        # Release SQLite locks before contacting the local model.
        semantic_facts = semantic_search(
            user_text, active, candidate_limit, settings.embedding_port, settings.embedding_model
        )
    with _memory_db() as db:
        if semantic_facts:
            # A memory may have been forgotten or changed while inference ran.
            current = {review_token(json.loads(row[0])) for row in db.execute(
                "SELECT record FROM facts WHERE coalesce(json_extract(record, '$.status'), 'active') = 'active'"
            )}
            semantic_facts = [fact for fact in semantic_facts if review_token(fact) in current]
        if semantic_facts:
            lexical = _retrieve_facts(db, user_text, candidate_limit, matches_only=True)
            relevant_facts = _fuse_rankings(lexical, semantic_facts, relevant_limit)
        else:
            relevant_facts = _retrieve_facts(db, user_text, relevant_limit)
        inactive = [json.loads(row[0]) for row in db.execute(
            "SELECT record FROM facts WHERE json_extract(record, '$.status') != 'active'"
        )]
        turns = [json.loads(row[0]) for row in db.execute("SELECT record FROM turns ORDER BY id")]
    # Do not feed a leading question and speculative reply back as event evidence.
    turns = [turn for turn in turns if isinstance(turn, dict)
             and not turn.get("withheld") and not policy.RECALL.search(turn.get("user", ""))]
    forgotten = [
        _normalize(fact["text"]) for fact in inactive
        if isinstance(fact, dict) and fact.get("status") == "forgotten"
    ]
    if forgotten:
        turns = [turn for turn in turns if isinstance(turn, dict)
                 and not any(_matches_memory(turn, text) for text in forgotten)]
    withheld = {
        (fact["category"], _normalize(fact["text"]))
        for fact in inactive
        if isinstance(fact, dict) and fact.get("status") in ("review", "rejected")
        and isinstance(fact.get("text"), str)
    }
    if withheld:
        turns = [
            turn for turn in turns if isinstance(turn, dict)
            and not any(
                (category, _normalize(text)) in withheld
                for text, category, _ in _conversation_candidates(
                    turn.get("user", ""), turn.get("assistant", "")
                )
            )
        ]
    stale = {
        _normalize(fact["text"]) for fact in inactive
        if isinstance(fact, dict) and fact.get("status") == "superseded"
    }
    if stale:
        turns = [
            turn for turn in turns
            if isinstance(turn, dict) and not any(_normalize(candidate.text) in stale
                       for candidate in _extract_fact_records(turn.get("user", "")))
        ]

    # Recent turns help with persistent recall after restarting the script.
    recent = turns[-recent_turns:] if recent_turns else []

    # Relevant older turns help when the user asks about a specific topic from earlier.
    older_turns = turns[:-recent_turns] if recent_turns else turns
    relevant_old = sorted(
        [
            turn
            for turn in older_turns
            if isinstance(turn, dict)
            and _score(user_text, turn.get("user", "")) > 0
        ],
        key=lambda turn: _score(user_text, turn.get("user", "")),
        reverse=True,
    )[:relevant_limit]

    remaining = max(0, int(settings.max_context_chars))
    lines: list[str] = []
    last_heading = None

    def include(heading: str, entry: str) -> bool:
        nonlocal remaining, last_heading
        block = entry if heading == last_heading else f"{heading}\n{entry}"
        cost = len(block) + int(bool(lines))
        if cost > remaining:
            return False
        remaining -= cost
        if heading != last_heading:
            lines.append(heading)
        lines.append(entry)
        last_heading = heading
        return True

    # Keep retrieval order across categories and never separate a label from its entry.
    headings = {
        MemoryCategory.AKIRA_OPINION: "Akira's opinions:",
        MemoryCategory.SHARED_EVENT: "Shared experiences:",
        MemoryCategory.RELATIONSHIP_CONTEXT: "Relationship context:",
        MemoryCategory.TEMPORARY_CONTEXT: "Temporary context:",
    }
    for fact in relevant_facts:
        heading = headings.get(fact.get("category"), "Long-term facts/preferences:")
        include(heading, f"- {fact['text']}")

    for turn in relevant_old:
        entry = f"- User said: {turn.get('user', '')}"
        if turn.get("assistant"):
            entry += f"\n  Akira replied: {turn['assistant'][:180]}"
        include("Relevant older conversation snippets:", entry)

    # Select newest turns first, then present them in chronological order.
    recent_start = len(lines) + 1  # Leave the heading in place.
    for turn in reversed(recent):
        entry = f"- User: {turn.get('user', '')}"
        if turn.get("assistant"):
            entry += f"\n  Akira: {turn['assistant'][:220]}"
        include("Recent persistent conversation history:", entry)
    lines[recent_start:] = reversed(lines[recent_start:])

    return "\n".join(lines).strip()


def clear_memory() -> None:
    save_memory(_blank_memory())
