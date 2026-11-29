ALTER TABLE comp_track_write_coordination ADD COLUMN report_swap_event_id TEXT;

-- Keep a report swap tied to the exact verified write. A replacement event
-- automatically takes back presentation authority, including from older clients.
CREATE FUNCTION flip_comp_report_track_swaps(changes JSONB)
RETURNS SETOF comp_track_write_coordination LANGUAGE plpgsql AS $$
DECLARE
    changed_count INTEGER;
BEGIN
    RETURN QUERY
        UPDATE comp_track_write_coordination AS track
        SET report_swap_event_id = CASE WHEN track.report_swap_event_id = track.event_id THEN NULL ELSE track.event_id END,
            revision = nextval('comp_track_write_revision_seq'),
            updated_at = now()
        FROM jsonb_to_recordset(changes) AS expected(event_id TEXT, revision BIGINT)
        WHERE track.event_id = expected.event_id AND track.revision = expected.revision
            AND track.artwork_sha256 <> ''
        RETURNING track.*;
    GET DIAGNOSTICS changed_count = ROW_COUNT;
    IF changed_count <> jsonb_array_length(changes) THEN
        RAISE EXCEPTION 'COMP coordination changed. Reopen the report and try the swap again.' USING ERRCODE = '40001';
    END IF;
END;
$$;
