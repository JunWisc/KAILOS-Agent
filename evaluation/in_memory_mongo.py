from __future__ import annotations

import copy
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple


_MISSING = object()


def _get_field(doc: Dict[str, Any], path: str) -> Any:
    value: Any = doc
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return _MISSING
        value = value[part]
    return value


def _set_field(doc: Dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    current = doc
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = copy.deepcopy(value)


def _unset_field(doc: Dict[str, Any], path: str) -> None:
    parts = path.split(".")
    current = doc
    for part in parts[:-1]:
        current = current.get(part)
        if not isinstance(current, dict):
            return
    current.pop(parts[-1], None)


def _compare_operator(value: Any, operator: str, expected: Any, exists: bool) -> bool:
    if operator == "$exists":
        return exists is bool(expected)
    if operator == "$ne":
        return (not exists) or value != expected
    if operator == "$in":
        if not exists:
            return False
        if isinstance(value, (list, tuple, set)):
            return any(item in expected for item in value)
        return value in expected
    if operator == "$nin":
        if not exists:
            return True
        if isinstance(value, (list, tuple, set)):
            return all(item not in expected for item in value)
        return value not in expected
    if not exists:
        return False
    if operator == "$gte":
        return value >= expected
    if operator == "$lte":
        return value <= expected
    if operator == "$gt":
        return value > expected
    if operator == "$lt":
        return value < expected
    raise NotImplementedError(f"Unsupported query operator: {operator}")


def matches(doc: Dict[str, Any], query: Optional[Dict[str, Any]]) -> bool:
    query = query or {}
    for key, expected in query.items():
        if key == "$or":
            if not any(matches(doc, subquery) for subquery in expected):
                return False
            continue
        if key == "$and":
            if not all(matches(doc, subquery) for subquery in expected):
                return False
            continue
        if key.startswith("$"):
            raise NotImplementedError(f"Unsupported top-level query operator: {key}")

        value = _get_field(doc, key)
        exists = value is not _MISSING
        if isinstance(expected, dict) and any(str(k).startswith("$") for k in expected):
            actual = None if value is _MISSING else value
            if not all(_compare_operator(actual, op, exp, exists) for op, exp in expected.items()):
                return False
        else:
            if not exists or value != expected:
                return False
    return True


def _sort_value(value: Any) -> Tuple[int, Any]:
    if value is _MISSING or value is None:
        return (1, "")
    if isinstance(value, datetime):
        return (0, value.timestamp())
    if isinstance(value, (int, float)):
        return (0, value)
    return (0, str(value))


class Cursor:
    def __init__(self, docs: Iterable[Dict[str, Any]]):
        self._docs = [copy.deepcopy(doc) for doc in docs]

    def sort(self, key_or_list, direction: Optional[int] = None):
        if isinstance(key_or_list, str):
            specs = [(key_or_list, 1 if direction is None else int(direction))]
        else:
            specs = list(key_or_list)
        for key, order in reversed(specs):
            self._docs.sort(
                key=lambda doc, k=key: _sort_value(_get_field(doc, k)),
                reverse=int(order) < 0,
            )
        return self

    def limit(self, count: int):
        self._docs = self._docs[: max(0, int(count))]
        return self

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        return iter(self._docs)

    def __len__(self) -> int:
        return len(self._docs)


class Collection:
    def __init__(self, name: str):
        self.name = name
        self._docs: List[Dict[str, Any]] = []
        self._next_id = 1

    def create_index(self, *args, **kwargs):
        return kwargs.get("name") or "in_memory_index"

    def insert_one(self, doc: Dict[str, Any]):
        stored = copy.deepcopy(doc)
        if "_id" not in stored:
            stored["_id"] = f"{self.name}:{self._next_id:06d}"
            self._next_id += 1
        self._docs.append(stored)
        if "_id" not in doc:
            doc["_id"] = stored["_id"]
        return SimpleNamespace(inserted_id=stored["_id"])

    def insert_many(self, docs: Iterable[Dict[str, Any]]):
        ids = [self.insert_one(doc).inserted_id for doc in docs]
        return SimpleNamespace(inserted_ids=ids)

    def find(self, query: Optional[Dict[str, Any]] = None, *args, **kwargs):
        return Cursor(doc for doc in self._docs if matches(doc, query))

    def find_one(self, query: Optional[Dict[str, Any]] = None, *args, **kwargs):
        sort = kwargs.get("sort")
        cursor = self.find(query)
        if sort:
            cursor.sort(sort)
        docs = list(cursor.limit(1))
        return docs[0] if docs else None

    def update_one(self, query: Dict[str, Any], update: Dict[str, Any], upsert: bool = False):
        index = next((i for i, doc in enumerate(self._docs) if matches(doc, query)), None)
        created = False
        if index is None:
            if not upsert:
                return SimpleNamespace(upserted_id=None, modified_count=0, matched_count=0)
            base: Dict[str, Any] = {}
            for key, value in query.items():
                if key.startswith("$") or isinstance(value, dict):
                    continue
                _set_field(base, key, value)
            if "_id" not in base:
                base["_id"] = f"{self.name}:{self._next_id:06d}"
                self._next_id += 1
            self._docs.append(base)
            index = len(self._docs) - 1
            created = True

        doc = self._docs[index]
        before = copy.deepcopy(doc)
        if created:
            for key, value in (update.get("$setOnInsert") or {}).items():
                _set_field(doc, key, value)
        for key, value in (update.get("$set") or {}).items():
            _set_field(doc, key, value)
        for key, value in (update.get("$inc") or {}).items():
            current = _get_field(doc, key)
            if current is _MISSING or current is None:
                current = 0
            _set_field(doc, key, current + value)
        for key in (update.get("$unset") or {}).keys():
            _unset_field(doc, key)
        for key, value in (update.get("$push") or {}).items():
            current = _get_field(doc, key)
            if current is _MISSING or not isinstance(current, list):
                current = []
            else:
                current = list(current)
            current.append(copy.deepcopy(value))
            _set_field(doc, key, current)

        return SimpleNamespace(
            upserted_id=doc.get("_id") if created else None,
            modified_count=1 if before != doc else 0,
            matched_count=0 if created else 1,
        )

    def delete_many(self, query: Dict[str, Any]):
        before = len(self._docs)
        self._docs = [doc for doc in self._docs if not matches(doc, query)]
        return SimpleNamespace(deleted_count=before - len(self._docs))

    def count_documents(self, query: Optional[Dict[str, Any]] = None) -> int:
        return sum(1 for doc in self._docs if matches(doc, query))

    def all_documents(self) -> List[Dict[str, Any]]:
        return copy.deepcopy(self._docs)


class InMemoryDB:
    def __init__(self):
        self._collections: Dict[str, Collection] = {}

    def __getitem__(self, name: str) -> Collection:
        if name not in self._collections:
            self._collections[name] = Collection(name)
        return self._collections[name]

    def list_collection_names(self) -> List[str]:
        return list(self._collections)
