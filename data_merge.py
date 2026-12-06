"""Safe exact-key merging for campaign-specific recipient data."""

def merge_additional_rows(base_rows, base_headers, extra_headers, extra_rows, base_key, extra_key):
    """Merge one campaign-specific CSV into recipient rows using an exact key match."""
    if base_key not in base_headers or extra_key not in extra_headers:
        raise ValueError("Choose valid matching columns from both CSV files.")
    added_headers = [h for h in extra_headers if h != extra_key]
    collisions = [h for h in added_headers if h in base_headers]
    if collisions:
        raise ValueError("These columns already exist in the recipient data: " + ", ".join(collisions) + ". Rename them in the additional CSV to avoid overwriting existing information.")

    def norm(value):
        return str(value or "").strip().casefold()

    base_index = {}
    for idx, row in enumerate(base_rows):
        key = norm(row.get(base_key))
        if not key:
            continue
        if key in base_index:
            raise ValueError(f"The recipient list contains duplicate values in '{base_key}': {row.get(base_key)}.")
        base_index[key] = idx

    extra_index = {}
    blank_extra = 0
    for row in extra_rows:
        key = norm(row.get(extra_key))
        if not key:
            blank_extra += 1
            continue
        if key in extra_index:
            raise ValueError(f"The additional CSV contains duplicate values in '{extra_key}': {row.get(extra_key)}.")
        extra_index[key] = row

    merged = [dict(row) for row in base_rows]
    matched = 0
    missing = []
    for idx, row in enumerate(merged):
        key = norm(row.get(base_key))
        extra = extra_index.get(key) if key else None
        if extra is None:
            missing.append({"row": idx + 2, "key": row.get(base_key, "")})
            continue
        matched += 1
        for header in added_headers:
            row[header] = extra.get(header, "")

    unmatched_extra = [r.get(extra_key, "") for k, r in extra_index.items() if k not in base_index]
    return merged, list(base_headers) + added_headers, {
        "matched": matched, "recipient_count": len(base_rows),
        "recipients_without_data": missing[:100], "missing_count": len(missing),
        "extra_records": unmatched_extra[:100], "extra_record_count": len(unmatched_extra),
        "blank_key_rows": blank_extra, "columns_added": added_headers,
        "base_key": base_key, "additional_key": extra_key,
    }
