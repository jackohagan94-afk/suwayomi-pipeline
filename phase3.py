from __future__ import annotations
from models import ResolvedMapping
from log import log
from persist import has as has_mapping, record as save_mapping
import suwayomi
import reporter


def _category_names(entry) -> list[str]:
    raw = []
    if entry.metadata.get("category"):
        raw.append(entry.metadata["category"])
    raw.extend(entry.metadata.get("categories", []))
    names = []
    seen = set()
    for name in raw:
        cleaned = str(name).strip()
        key = cleaned.casefold()
        if cleaned and key not in seen:
            names.append(cleaned)
            seen.add(key)
    return names


def _load_category_cache(url: str) -> dict[str, int]:
    cache = {}
    for category in suwayomi.get_categories(url):
        cache[category["name"].casefold()] = category["id"]
    return cache


def _ensure_category(url: str, cache: dict[str, int], name: str) -> int | None:
    key = name.casefold()
    if key in cache:
        return cache[key]

    category = suwayomi.create_category(url, name)
    if not category:
        return None

    cache[key] = category["id"]
    return category["id"]


def _assign_categories(url: str, manga_id: int, names: list[str],
                       cache: dict[str, int]) -> tuple[list[str], list[str]]:
    assigned = []
    failed = []
    for name in names:
        category_id = _ensure_category(url, cache, name)
        if category_id is None:
            failed.append(name)
            continue
        if suwayomi.assign_category(url, manga_id, category_id):
            assigned.append(name)
        else:
            failed.append(name)
    return assigned, failed


def _best_source_name(sources: list[dict], source_id: str) -> str:
    for s in sources:
        if s["id"] == source_id:
            return s["name"]
    return source_id


def import_mappings(mappings: list[ResolvedMapping], instances: dict[str, dict],
                    bind_tracker: bool = False, dry_run: bool = False,
                    sources_cache: dict[str, list[dict]] | None = None) -> dict[str, int]:
    stats = {"imported": 0, "already_in_library": 0, "no_match": 0, "skipped_dup": 0, "errors": 0}
    total = len(mappings)

    if sources_cache is None:
        sources_cache = {}
    category_cache: dict[str, dict[str, int]] = {}

    for i, m in enumerate(mappings, 1):
        entry = m.source_entry
        route = entry.route
        inst = instances.get(route, {})
        url = inst.get("url", "http://localhost:4567")
        primary = entry.title_candidates[0] if entry.title_candidates else "?"
        src_name = entry.source

        if not m.matched_manga:
            stats["no_match"] += 1
            log("P3", i, total, primary, src_name, "no match, skipping")
            reporter.record_import(entry, None, "no_match")
            continue

        manga = m.matched_manga
        al_id = entry.external_id

        if has_mapping(route, entry.source, al_id):
            log("P3", i, total, primary, src_name,
                "already imported (mapping exists), skipping")
            stats["skipped_dup"] += 1
            reporter.record_import(entry, manga["id"], "skipped_dup")
            continue

        if manga.get("inLibrary"):
            log("P3", i, total, primary, src_name, "already in library (Suwayomi)")
            stats["already_in_library"] += 1
            reporter.record_import(entry, manga["id"], "already_in_library")
        elif dry_run:
            log("P3", i, total, primary, src_name, "[DRY RUN] would add to library")
            stats["imported"] += 1
            reporter.record_import(entry, manga["id"], "dry_run")
            continue
        else:
            result = suwayomi.add_to_library(url, manga["id"])
            if not result:
                log("P3", i, total, primary, src_name, "FAILED to add to library")
                stats["errors"] += 1
                reporter.record_import(entry, manga["id"], "failed")
                continue
            log("P3", i, total, primary, src_name, "added to library")
            stats["imported"] += 1
            reporter.record_import(entry, manga["id"], "imported")

        category_names = _category_names(entry)
        if category_names:
            if dry_run:
                log("P3", i, total, primary, src_name,
                    f"[DRY RUN] would assign categories: {', '.join(category_names)}")
            else:
                if url not in category_cache:
                    category_cache[url] = _load_category_cache(url)
                cache = category_cache[url]
                assigned, failed = _assign_categories(url, manga["id"], category_names, cache)
                if assigned:
                    log("P3", i, total, primary, src_name,
                        f"categories: {', '.join(assigned)}")
                if failed:
                    stats["errors"] += 1
                    log("P3", i, total, primary, src_name,
                        f"FAILED categories: {', '.join(failed)}")

        if bind_tracker and al_id and not dry_run:
            ok = suwayomi.bind_tracker(url, manga["id"], al_id)
            log("P3", i, total, primary, src_name,
                f"{'bound' if ok else 'FAILED'} tracker (AniList #{al_id})")

        if not dry_run:
            source_name = _best_source_name(
                sources_cache.get(route, []), m.instance)
            save_mapping(route, entry.source, al_id, manga["id"],
                         manga.get("title", primary), source_name)

    return stats
