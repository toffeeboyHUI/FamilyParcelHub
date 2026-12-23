"""Conservative station aliases from already merged physical-parcel evidence."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import defaultdict

from .place_aliases import (PlaceAliasError, current_pickup, original_place_names,
                            place_key, validate_groups)


def _name(value):
    return value.strip() if isinstance(value, str) and 0 < len(value.strip()) <= 512 else ""


def _key(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", _name(value))).casefold()


def _type(value):
    if "丰巢" in value or "快递柜" in value or "智能柜" in value:
        return "cabinet"
    if "驿站" in value or "代收点" in value:
        return "station"
    if re.search(r"门店|便利店|超市|商店", value):
        return "store"
    return "other"


def location_groups(parcels, manual_groups=(), now=None):
    """Same code alone across distinct parcels is never station identity.

    Aliases may be joined only inside one already-deduplicated physical parcel
    when its current usable pickup sources report that same code. Incompatible
    explicit cabinet/station/store types and conflicting pickup codes stay apart.
    Original locations are retained; this projection changes display grouping.
    """
    parcels = list(parcels)
    parents, labels, reasons = {}, defaultdict(set), set()
    component_types = defaultdict(set)

    def add(value):
        name = _name(value)
        if not name:
            return ""
        key = _key(name)
        parents.setdefault(key, key)
        labels[key].add(name)
        if _type(name) != "other":
            component_types[find(key)].add(_type(name))
        return key

    def find(key):
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    def union(left, right):
        a, b = find(left), find(right)
        if a != b:
            kinds = component_types[a] | component_types[b]
            if len(kinds) > 1:
                return
            parent, child = min(a, b), max(a, b)
            parents[child] = parent
            component_types[parent] = kinds
        reasons.update((left, right))

    for parcel in parcels:
        add(parcel.get("location"))
        sources = parcel.get("pickup_code_sources")
        for source in sources if isinstance(sources, list) else []:
            if isinstance(source, dict):
                add(source.get("location"))
        if not current_pickup(parcel, now) or parcel.get("pickup_code_conflict"):
            continue
        codes = defaultdict(set)
        for source in sources if isinstance(sources, list) else []:
            if (not isinstance(source, dict) or source.get("absent")
                    or source.get("status") != "pending"
                    or not (source.get("eligible") is True or source.get("fallback_eligible") is True)):
                continue
            code = unicodedata.normalize("NFKC", str(source.get("pickup_code") or "")).strip().upper()
            place = _name(source.get("location"))
            if code and place:
                codes[code].add(place)
        for places in codes.values():
            explicit_types = {_type(place) for place in places} - {"other"}
            if len(explicit_types) > 1:
                continue
            keys = [add(place) for place in places]
            for key in keys[1:]:
                union(keys[0], key)

    grouped = defaultdict(set)
    for key, names in labels.items():
        grouped[find(key)].update(names)

    def display_name(names):
        generic = {"菜鸟驿站", "门口驿站", "驿站", "代收点", "丰巢柜", "丰巢智能柜"}
        return max(names, key=lambda name: (name not in generic, _type(name) != "other", min(len(name), 60), name))

    result = []
    for parcel in parcels:
        item = dict(parcel)
        item.pop("location_manual_group_id", None)
        item.pop("location_alias_conflict", None)
        item["location_original_names"] = original_place_names(parcel)
        key = _key(parcel.get("location"))
        if not current_pickup(parcel, now):
            # Current naming preferences do not rewrite a collected/historical
            # record into today's pickup location.
            original = _name(parcel.get("location"))
            item.update(location_group_id=hashlib.sha256(key.encode()).hexdigest()[:20] if key else "",
                        location_display=original, location_aliases=[original] if original else [],
                        location_merge_reason="original")
        elif key in parents:
            group = find(key)
            aliases = sorted(grouped[group])
            item.update(location_group_id=hashlib.sha256(group.encode()).hexdigest()[:20],
                        location_display=display_name(aliases), location_aliases=aliases,
                        location_merge_reason="same_parcel_same_code" if any(_key(a) in reasons for a in aliases)
                        else "same_name")
        else:
            item.update(location_group_id="", location_display="", location_aliases=[], location_merge_reason="same_name")
        item["location_alias_sources"] = [{"name": alias, "kind": item["location_merge_reason"],
                                            "group_id": item["location_group_id"]}
                                           for alias in item["location_aliases"]]
        result.append(item)
    return _manual_projection(result, manual_groups, now)


def _manual_projection(parcels, groups, now):
    try:
        groups = validate_groups(groups)
    except PlaceAliasError:
        return parcels  # A malformed preference must never create a new join.
    groups_by_id = {group["id"]: group for group in groups}
    owners = {place_key(name): group["id"] for group in groups
              for name in [group["display_name"], *group["aliases"]]}
    for item in parcels:
        if not current_pickup(item, now):
            continue
        aliases = item["location_aliases"]
        primary = owners.get(place_key(item.get("location")))
        candidates = {owners[place_key(name)] for name in aliases if place_key(name) in owners}
        selected = primary or (next(iter(candidates)) if len(candidates) == 1 else None)
        if not selected:
            if len(candidates) > 1:
                # Explicitly separated manual groups cannot be bridged by an
                # automatic alias chain whose primary name is still unknown.
                original = _name(item.get("location"))
                item.update(location_group_id=hashlib.sha256(_key(original).encode()).hexdigest()[:20] if original else "",
                            location_display=original, location_aliases=[original] if original else [],
                            location_merge_reason="original", location_alias_conflict=True)
                item["location_alias_sources"] = [{"name": name, "kind": "original", "group_id": ""}
                                                    for name in item["location_aliases"]]
            continue
        group = groups_by_id[selected]
        manual_names = [group["display_name"], *group["aliases"]]
        manual_keys = {place_key(name) for name in manual_names}
        allowed = [name for name in aliases if owners.get(place_key(name), selected) == selected]
        names = sorted(set([*manual_names, *allowed]), key=lambda name: (place_key(name), name))
        item.update(location_group_id="manual-" + selected, location_manual_group_id=selected,
                    location_display=group["display_name"], location_aliases=names,
                    location_merge_reason="manual")
        item["location_alias_sources"] = [
            {"name": name, "kind": "manual" if place_key(name) in manual_keys else "same_parcel_same_code",
             "group_id": selected} for name in names]
    return parcels
