from splined_media_tags import utc_now

VALID_ALBUM_STATUSES = {
    "unprocessed",
    "incomplete",
    "processed",
    "bypassed",
    "timeout",
}


def aggregate_artist(statuses: list[str]) -> str:
    if "bypassed" in statuses:
        return "contains-bypass"
    if any(status in {"incomplete", "timeout", "partial", "error"} for status in statuses):
        return "partial"
    if statuses and all(status == "processed" for status in statuses):
        return "complete"
    if "processed" in statuses:
        return "partial"
    return "unprocessed"


def album_counts_toward_artist_status(
    compilation: object, musicbrainz_albumid: object
) -> bool:
    """Match the Artist file-list boundary used by Windows and the WebGUI.

    An unidentified COMP fallback is track-scoped and may be associated with
    any credited Artist. Its folder-wide progress must not make that Artist
    partial. Identified compilations remain ordinary Artist Album cards.
    """
    return not bool(compilation) or bool(str(musicbrainz_albumid or "").strip())


def artist_album_statuses(
    connection, artist_key: str
) -> list[str]:
    return [
        str(row[0])
        for row in connection.execute(
            "SELECT status FROM albums WHERE artist_key=? "
            "AND (COALESCE(compilation,0)=0 "
            "OR TRIM(COALESCE(musicbrainz_albumid,''))<>'')",
            (artist_key,),
        )
    ]


def update_artist_aggregate(
    connection,
    artist_key: str,
    statuses: list[str] | None = None,
) -> None:
    if statuses is None:
        statuses = artist_album_statuses(connection, artist_key)
    counts = {name: statuses.count(name) for name in VALID_ALBUM_STATUSES}
    connection.execute(
        "UPDATE artists SET status=?, album_count=?, unprocessed_count=?, "
        "processed_count=?, bypassed_count=?, timeout_count=?, updated_at=? "
        "WHERE artist_key=?",
        (
            aggregate_artist(statuses),
            len(statuses),
            counts["unprocessed"] + counts["incomplete"],
            counts["processed"],
            counts["bypassed"],
            counts["timeout"],
            utc_now(),
            artist_key,
        ),
    )
