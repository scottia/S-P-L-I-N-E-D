from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest import mock

import splined_scan as scan


class ManualCompilationDecisionTests(unittest.TestCase):
    def test_comp_upload_from_empty_results_carries_only_the_uploaded_cover(self) -> None:
        payload = {
            "action": "webgui-embed-upload",
            "artwork": {"image": "/api/image/disposable-cover"},
        }
        with mock.patch.object(scan.core, "read_input", return_value=json.dumps(payload)):
            action, candidate, changes = scan._manual_choose_release(
                [], current_release_id="", inspected_resolutions={},
                authority={}, friendly={},
            )
        self.assertEqual(action, "uploaded")
        self.assertEqual(candidate.source, "local-files")
        self.assertEqual(changes["webgui_artwork"]["image"], payload["artwork"]["image"])
        self.assertNotIn("recording_id", changes)
        self.assertNotIn("artist_id", changes)

    def test_coverless_selected_release_keeps_alternate_results_available(self) -> None:
        selected = SimpleNamespace(release_mbid="selected")
        alternate = SimpleNamespace(release_mbid="alternate")

        self.assertTrue(
            scan._selected_release_has_no_artwork(
                [], [selected, alternate], selected
            )
        )
        self.assertFalse(
            scan._selected_release_has_no_artwork(
                [SimpleNamespace()], [selected, alternate], selected
            )
        )
        self.assertFalse(
            scan._selected_release_has_no_artwork([], [], selected)
        )

    def test_webgui_comp_opens_release_results_before_artwork_provider_work(self) -> None:
        primary_id = "00000000-1241-4162-836f-7b8e79deaa58"
        featured_id = "b9a06530-1241-4162-836f-7b8e79deaa58"
        track = SimpleNamespace(
            path=Path("Because the Night.flac"),
            artist="Primary Artist; 10,000 Maniacs",
            title="Because the Night",
            album="Billboard Hot 100 Singles of 1994",
            album_artist="Various Artists",
            artist_mbid=f"{primary_id}; {featured_id}",
            recording_mbid="2ee5c11c-9e1a-4812-844b-c06530e5e600",
        )
        release = SimpleNamespace(release_mbid="release-id", recording_mbid=track.recording_mbid)
        identity = SimpleNamespace(
            candidates=(release,), error="", warnings=(),
            identity_status="valid", identity_message="Recording verified",
            recording_status="valid", artist_status="valid",
            friendly_artist="10,000 Maniacs", friendly_title=track.title,
            focused_artist_mbid=featured_id, used_fuzzy_search=False,
        )
        with (
            mock.patch.object(
                scan.core,
                "compilation_manual_album_eligible",
                return_value=True,
                create=True,
            ),
            mock.patch.object(
                scan.core,
                "compilation_manual_track_eligible",
                return_value=(True, ""),
                create=True,
            ),
            mock.patch.object(
                scan.core,
                "compilation_mbids",
                side_effect=lambda value: set(value.split("; ")) if value else set(),
                create=True,
            ),
            mock.patch.object(scan.core, "ui_cancelled", return_value=False),
            mock.patch.object(scan, "_manual_musicbrainz_options", return_value=object()),
            mock.patch.object(
                scan.core,
                "compilation_resolve_interactive_identity",
                return_value=identity,
                create=True,
            ) as resolve,
            mock.patch.object(
                scan.core,
                "compilation_local_artwork_rows",
                return_value=[],
                create=True,
            ) as local_artwork,
            mock.patch.object(
                scan, "_manual_choose_release", return_value=("exit-album", None, {})
            ) as choose_release,
            mock.patch.object(scan, "_manual_remote_candidates") as remote,
            mock.patch.object(scan.core, "emit_ui"),
            mock.patch.object(scan.core, "debug_log"),
        ):
            continued = scan.run_manual_compilation_album(
                SimpleNamespace(path=Path("Billboard Hot 100 Singles of 1994")),
                [track],
                http=object(),
                config_file=Path("config.toml"),
                cfg={"mode": "read"},
                sources=[],
                cache=Path("cache"),
                format_order=["jpeg"],
                summary=SimpleNamespace(unresolved=0),
                api_queried=set(),
                unresolved_items=[],
                state={},
                target_track_paths={str(track.path)},
                selected_artist_name="10,000 Maniacs",
                musicbrainz_results_first=True,
            )

        self.assertFalse(continued)
        resolve.assert_called_once()
        self.assertEqual(resolve.call_args.args[3].artist, "10,000 Maniacs")
        self.assertEqual(resolve.call_args.args[3].artist_mbid, track.artist_mbid)
        self.assertEqual(local_artwork.call_count, 2)
        self.assertEqual(local_artwork.call_args.args[2].artist_mbid, featured_id)
        choose_release.assert_called_once_with(
            [release],
            current_release_id="",
            inspected_resolutions={},
            authority={
                "artist_id": primary_id,
                "release_id": "",
                "recording_id": track.recording_mbid,
            },
            friendly={
                "artist": track.artist,
                "album": "",
                "track": track.title,
            },
            identity=identity,
            current_album={
                "artist": "Various Artists",
                "title": "Billboard Hot 100 Singles of 1994",
                "release_id": "",
            },
            existing_rows=[],
            can_back=False,
            local_first=False,
            advanced_search=False,
            verified_recording_id=track.recording_mbid,
            discovery_artist_ids=track.artist_mbid,
        )
        remote.assert_not_called()

    def test_comp_musicbrainz_discovery_reuses_service_session_cache(self) -> None:
        track = SimpleNamespace(
            path=Path("Miss You.flac"), artist="Aaliyah", title="Miss You",
            album="Billboard 2003", album_artist="Various Artists",
            artist_mbid="4bd95eea-b9f6-4d70-a36c-cfea77431553",
            recording_mbid="e1efc38f-1f86-4c2c-bd90-df1e0796f789",
        )
        release = SimpleNamespace(release_mbid="release-id", recording_mbid=track.recording_mbid)
        identity = SimpleNamespace(
            candidates=(release,), error="", warnings=(), identity_status="valid",
            identity_message="Recording verified", recording_status="valid",
            artist_status="valid", friendly_artist=track.artist,
            friendly_title=track.title, focused_artist_mbid=track.artist_mbid,
            used_fuzzy_search=False,
        )
        shared_state = {}
        debug = []
        with (
            mock.patch.object(scan.core, "compilation_manual_album_eligible", return_value=True, create=True),
            mock.patch.object(scan.core, "compilation_manual_track_eligible", return_value=(True, ""), create=True),
            mock.patch.object(scan.core, "compilation_mbids", side_effect=lambda value: {value} if value else set(), create=True),
            mock.patch.object(scan.core, "ui_cancelled", return_value=False),
            mock.patch.object(scan, "_manual_musicbrainz_options", return_value=object()),
            mock.patch.object(scan.core, "compilation_resolve_interactive_identity", return_value=identity, create=True) as resolve,
            mock.patch.object(scan.core, "compilation_local_artwork_rows", return_value=[], create=True),
            mock.patch.object(scan, "_manual_choose_release", return_value=("exit-album", None, {})),
            mock.patch.object(scan.core, "emit_ui"),
            mock.patch.object(scan.core, "debug_log", side_effect=debug.append),
        ):
            for _ in range(2):
                scan.run_manual_compilation_album(
                    SimpleNamespace(path=Path("Billboard 2003")), [track],
                    http=object(), config_file=Path("config.toml"),
                    cfg={"mode": "read"}, sources=[], cache=Path("cache"),
                    format_order=["jpeg"], summary=SimpleNamespace(unresolved=0),
                    api_queried=set(), unresolved_items=[], state=shared_state,
                    target_track_paths={str(track.path)},
                    musicbrainz_results_first=True,
                )

        resolve.assert_called_once()
        discovery = [line for line in debug if line.startswith("compilation.manual.discovery ")]
        self.assertEqual(len(discovery), 2)
        self.assertIn("cached=False", discovery[0])
        self.assertIn("cached=True", discovery[1])

    def test_advanced_ids_preserve_rejected_text_then_persist_only_validated_ids(self) -> None:
        track = SimpleNamespace(
            path=Path("Because the Night.flac"), artist="10,000 Maniacs",
            title="Because the Night", album="Billboard 1994",
            album_artist="Various Artists", album_mbid=None, compilation="1",
            artist_mbid="b9a06530-1241-4162-836f-7b8e79deaa58",
            recording_mbid="2ee5c11c-9e1a-4812-844b-c06530e5e600",
        )
        corrected_artist = "33333333-3333-4333-8333-333333333333"
        corrected_recording = "44444444-4444-4444-8444-444444444444"
        release = SimpleNamespace(
            release_mbid="55555555-5555-4555-8555-555555555555",
            recording_mbid=corrected_recording,
            recording_artist=track.artist,
            release_artist=track.artist,
            recording_title=track.title,
            release_title="Campfire Songs",
            release_date="2004", country="US", release_class="album",
            release_group_mbid="66666666-6666-4666-8666-666666666666",
            release_group_title="Campfire Songs", artist_mbids_key=corrected_artist,
            class_rank=0, score=100,
        )
        valid = SimpleNamespace(
            candidates=(release,), error="", warnings=(),
            identity_status="valid", identity_message="validated",
            recording_status="valid", artist_status="valid",
            friendly_artist=track.artist, friendly_title=track.title,
            focused_artist_mbid=corrected_artist, used_fuzzy_search=False,
        )
        invalid = SimpleNamespace(
            candidates=(), error="Invalid Artist ID", warnings=(),
            identity_status="invalid", identity_message="Invalid Artist ID",
            recording_status="unresolved", artist_status="invalid",
            friendly_artist=track.artist, friendly_title=track.title,
            focused_artist_mbid="", used_fuzzy_search=False,
        )
        prompts = []
        responses = iter([
            json.dumps({
                "action": "manual-authority-query", "artist_id": "not-a-uuid",
                "release_id": "", "recording_id": track.recording_mbid,
                "edited": "all",
            }),
            json.dumps({
                "action": "manual-authority-query", "artist_id": corrected_artist,
                "release_id": "", "recording_id": corrected_recording,
                "edited": "all",
            }),
            "__manual_album_exit__",
        ])

        def answer(_prompt, **context):
            prompts.append(context)
            return next(responses)

        persisted = []
        with (
            mock.patch.object(scan.core, "compilation_manual_album_eligible", return_value=True, create=True),
            mock.patch.object(scan.core, "compilation_manual_track_eligible", return_value=(True, ""), create=True),
            mock.patch.object(
                scan.core, "compilation_mbids",
                side_effect=lambda value: {
                    part.strip().casefold()
                    for part in str(value or "").replace(",", ";").split(";")
                    if len(part.strip()) == 36 and part.count("-") == 4
                },
                create=True,
            ),
            mock.patch.object(scan.core, "ui_cancelled", return_value=False),
            mock.patch.object(scan, "_manual_musicbrainz_options", return_value=object()),
            mock.patch.object(scan.core, "compilation_local_artwork_rows", return_value=[], create=True),
            mock.patch.object(
                scan.core, "compilation_resolve_interactive_identity",
                side_effect=[valid, invalid, valid], create=True,
            ) as resolve,
            mock.patch.object(scan.core, "read_input", side_effect=answer),
            mock.patch.object(scan.core, "emit_ui"),
            mock.patch.object(scan.core, "debug_log"),
        ):
            continued = scan.run_manual_compilation_album(
                SimpleNamespace(path=Path("Billboard 1994")), [track],
                http=object(), config_file=Path("config.toml"),
                cfg={"mode": "read"}, sources=[], cache=Path("cache"),
                format_order=["jpeg"], summary=SimpleNamespace(unresolved=0),
                api_queried=set(), unresolved_items=[], state={},
                target_track_paths={str(track.path)},
                persist_track_authority=lambda _track, recording, artist: persisted.append((recording, artist)),
                musicbrainz_results_first=True,
            )

        self.assertFalse(continued)
        self.assertEqual(resolve.call_count, 3)
        self.assertEqual(prompts[1]["authority"]["artist_mbids"], "not-a-uuid")
        self.assertEqual(prompts[2]["authority"]["artist_mbids"], corrected_artist)
        self.assertEqual(prompts[2]["authority"]["recording_mbid"], corrected_recording)
        self.assertEqual(persisted, [(corrected_recording, corrected_artist)])

    def test_webgui_candidate_choice_retains_prepared_track_artwork_request(self) -> None:
        candidate = mock.Mock()
        payload = {
            "action": "webgui-embed-track",
            "number": 1,
            "artwork": {
                "image": "/api/image/candidate",
                "adjustments": {"Brightness": 12},
                "upscale": True,
                "prepared_id": "a" * 32,
                "prepared_sha256": "b" * 64,
            },
        }
        with (
            mock.patch.object(scan, "fallback_top_candidates", return_value=[candidate]),
            mock.patch.object(scan, "fallback_suggested", return_value=candidate),
            mock.patch.object(scan, "render_candidate_table"),
            mock.patch.object(scan.core, "read_input", return_value=json.dumps(payload)),
        ):
            decision, selected, changes = scan._manual_choose_candidate(
                [candidate], {}, ["jpeg"]
            )

        self.assertEqual(decision, "selected")
        self.assertIs(selected, candidate)
        self.assertEqual(
            changes["webgui_artwork"],
            {
                "image": "/api/image/candidate",
                "adjustments": {"Brightness": 12},
                "upscale": True,
                "prepared_id": "a" * 32,
                "prepared_sha256": "b" * 64,
            },
        )

    def test_comp_existing_artwork_uses_only_a_distinct_embedded_thumb(self) -> None:
        from PIL import Image

        with TemporaryDirectory() as folder:
            album = Path(folder)
            cover = album / "cover.png"
            thumb = album / "embedded.jpg"
            Image.new("RGB", (80, 80), (220, 125, 45)).save(cover)
            Image.new("RGB", (40, 40), (220, 125, 45)).save(thumb)
            candidate = SimpleNamespace(path=thumb, format="JPEG", width=40, height=40)
            row = {
                "track_path": str(album / "01 - No Diggity.mp3"),
                "album_name": "Billboard",
                "embedded_track": True,
            }
            with mock.patch.object(scan, "embedded_candidate", return_value=candidate):
                self.assertEqual(scan._manual_emit_existing_artwork([row], album), [])
                Image.new("RGB", (40, 40), (45, 125, 220)).save(thumb)
                result = scan._manual_emit_existing_artwork([row], album)
                self.assertEqual(len(result), 1)
                self.assertEqual(result[0]["cover_path"], str(thumb))

    def test_webgui_existing_choice_can_embed_directly_with_adjustments(self) -> None:
        existing = {"album_name": "Aaliyah", "cover_path": "cover.webp"}
        payload = {
            "action": "webgui-embed-existing",
            "number": 1,
            "artwork": {
                "image": "/api/image/existing",
                "adjustments": {"Contrast": 9},
                "upscale": True,
                "prepared_id": "a" * 32,
                "prepared_sha256": "b" * 64,
            },
        }
        with mock.patch.object(
            scan.core, "read_input", return_value=json.dumps(payload)
        ):
            decision, selected, changes = scan._manual_choose_release(
                [], existing_rows=[existing]
            )

        self.assertEqual(decision, "existing-embed")
        self.assertIs(selected, existing)
        self.assertEqual(changes["webgui_artwork"], payload["artwork"])

    def test_webgui_comp_launch_keeps_existing_embed_available_without_artwork_provider_search(self) -> None:
        self._existing_comp_choice(local_first=False, verified=False)

    def test_preferred_album_search_checks_the_current_recording_before_local_embed(self) -> None:
        for verified in (True, False):
            with self.subTest(verified=verified):
                self._existing_comp_choice(local_first=True, verified=verified)

    def _existing_comp_choice(self, *, local_first, verified):
        track = SimpleNamespace(
            path=Path("Good for Me.flac"),
            artist="Amy Grant",
            title="Good for Me",
            album="Curated Compilation",
            album_artist="Various Artists",
            artist_mbid="f98711e5-06f7-43ed-8239-da0f61a9c460",
            recording_mbid="71d5f9b0-3085-4c4b-a7da-e326b9be60aa",
        )
        release_id = "5fe5b87d-f84b-4a52-94e5-10f6d6f74d1a"
        existing = {
            "album_name": "Heart in Motion",
            "musicbrainz_albumid": release_id,
            "cover_path": "embedded-previews/front.jpg",
            "embedded_track": True,
        }
        if local_first:
            existing["kind"] = "artist-album-cover-title"
        release = scan.core.Release(release_id, "Heart in Motion", "Amy Grant", None, None)
        candidate = SimpleNamespace(
            source="local-library", path=Path(existing["cover_path"]), width=1200, height=1200,
        )
        identity = SimpleNamespace(
            candidates=(), warnings=(), error="", identity_status="unresolved",
            recording_status="missing", artist_status="valid",
        )
        if verified:
            identity.identity_status = identity.recording_status = "valid"
        summary = SimpleNamespace(unresolved=0, installed=0, failed=0, selected=0, resolved=0)
        request = {
            "image": "/api/image/existing",
            "adjustments": {"Contrast": 9},
            "upscale": False,
            "prepared_id": "a" * 32,
            "prepared_sha256": "b" * 64,
        }
        info = {"width": 1200, "height": 1200}
        prepare = mock.Mock(return_value=(b"artwork", info, "jpeg"))
        verify = mock.Mock()
        with (
            mock.patch.object(scan.core, "compilation_manual_album_eligible", return_value=True, create=True),
            mock.patch.object(scan.core, "compilation_manual_track_eligible", return_value=(True, ""), create=True),
            mock.patch.object(scan.core, "compilation_mbids", side_effect=lambda value: {value} if value else set(), create=True),
            mock.patch.object(scan.core, "compilation_completed_track_paths", return_value=set(), create=True),
            mock.patch.object(scan.core, "ui_cancelled", return_value=False),
            mock.patch.object(scan.core, "compilation_resolve_interactive_identity", return_value=identity, create=True) as discover,
            mock.patch.object(scan.core, "compilation_local_artwork_rows", return_value=[existing], create=True),
            mock.patch.object(scan.core, "compilation_release_from_local", return_value=release, create=True),
            mock.patch.object(scan.core, "read_input", side_effect=(["m"] if local_first else []) + [json.dumps({
                "action": "webgui-embed-existing", "number": 1, "artwork": request,
            })]) as read,
            mock.patch.object(scan, "_manual_musicbrainz_options", return_value=object()),
            mock.patch.object(scan, "_manual_emit_existing_artwork", return_value=[existing]),
            mock.patch.object(scan, "_manual_local_candidates", return_value=[candidate]) as local,
            mock.patch.object(scan, "_manual_remote_candidates", return_value=([], [])) as remote,
            mock.patch.object(scan.strict_policy, "apply") as policy,
            mock.patch.object(scan.core, "compilation_replace_embedded", create=True) as write,
            mock.patch.object(scan.core, "compilation_record_application", return_value=True, create=True) as record,
            mock.patch.object(scan.core, "emit_ui"),
            mock.patch.object(scan.core, "debug_log"),
            mock.patch.object(scan, "_manual_progress"),
        ):
            continued = scan.run_manual_compilation_album(
                SimpleNamespace(path=Path("Curated Compilation")), [track],
                http=object(), config_file=Path("config.toml"), cfg={"mode": "write"},
                sources=[], cache=Path("cache"), format_order=["jpeg"],
                summary=summary, api_queried=set(), unresolved_items=[], state={},
                target_track_paths={str(track.path)}, prepare_selected_artwork=prepare,
                verify_embedded_artwork=verify, musicbrainz_results_first=True,
            )

        self.assertTrue(continued)
        local.assert_called_once_with([existing])
        discover.assert_called_once()
        remote.assert_not_called()
        self.assertEqual([call.kwargs["local_first"] for call in read.call_args_list],
                         [True, False] if local_first else [False])
        self.assertEqual(discover.call_args.args[3].recording_mbid, track.recording_mbid)
        self.assertEqual(policy.call_args.args[0], [candidate])
        prepare.assert_called_once_with(request)
        write.assert_called_once_with(track.path, b"artwork", "jpeg", info)
        verify.assert_called_once_with(track, b"artwork", info)
        self.assertEqual(record.call_args.kwargs["authority_validated"], verified)
        self.assertEqual(summary.installed, 1)

    def test_webgui_release_choice_can_embed_exact_release_artwork(self) -> None:
        release_id = "8f33a714-f8f6-4c8f-b6f3-8183f48c03bb"
        release = SimpleNamespace(
            release_mbid=release_id,
            recording_mbid="e1efc38f-1f86-4c2c-bd90-df1e0796f789",
            recording_artist="Aaliyah",
            release_artist="Aaliyah",
            recording_title="Miss You",
            release_title="I Care 4 U",
            release_date="2002",
            country="US",
            release_class="album",
            release_group_mbid="39dc6a4b-8128-4df9-a4a4-2cf776e94f6d",
            release_group_title="I Care 4 U",
            score=100,
            match_basis="exact-recording",
        )
        payload = {
            "action": "webgui-embed-release",
            "number": 1,
            "artwork": {
                "image": f"https://coverartarchive.org/release/{release_id}/front",
                "fallback_image": "https://coverartarchive.org/release-group/39dc6a4b-8128-4df9-a4a4-2cf776e94f6d/front",
                "adjustments": {"Contrast": 9},
                "upscale": True,
            },
        }
        with mock.patch.object(
            scan.core, "read_input", return_value=json.dumps(payload)
        ):
            decision, selected, changes = scan._manual_choose_release([release])

        self.assertEqual(decision, "selected-embed")
        self.assertIs(selected, release)
        self.assertEqual(changes["webgui_artwork"], payload["artwork"] | {
            "prepared_id": "", "prepared_sha256": "",
        })

        refinement = {"action": "manual-advanced-search", "artist": "Aaliyah"}
        for initial in ([], [release]):
            with self.subTest(initial_results=len(initial)), mock.patch.object(
                scan.core, "read_input", return_value=json.dumps(refinement),
            ) as prompt:
                decision, selected, changes = scan._manual_choose_release(initial)
                self.assertEqual(decision, "advanced-search")
                self.assertIsNone(selected)
                self.assertEqual(changes, refinement)
                self.assertEqual(len(prompt.call_args.kwargs["options"]), len(initial))

    def test_selected_artist_result_completes_without_second_release_lookup(self) -> None:
        selected_artist = "f98711e5-06f7-43ed-8239-da0f61a9c460"
        recording = "71d5f9b0-3085-4c4b-a7da-e326b9be60aa"
        release_id = "5fe5b87d-f84b-4a52-94e5-10f6d6f74d1a"
        track = SimpleNamespace(
            path=Path("Don't Answer Me.mp3"),
            artist="Alan Parsons Project",
            title="Don't Answer Me",
            album="Jaar Radio Top 2000",
            album_artist="Various Artists",
            artist_mbid="a6b68de3-ba6d-4280-b08f-52fb4fa002af",
            recording_mbid="0feda980-af4a-464c-a1b3-f56d6df612f3",
        )
        discovered = SimpleNamespace(
            release_mbid=release_id,
            recording_mbid=recording,
            recording_artist="The Alan Parsons Project",
            release_artist="The Alan Parsons Project",
            recording_title="Don't Answer Me",
            release_title="Ammonia Avenue",
            release_date="1984",
            country="US",
            release_class="album",
            release_group_mbid="2c786d45-f96a-4c24-b9f2-3c86c2e05492",
            release_group_title="Ammonia Avenue",
            artist_mbids_key=selected_artist,
            score=100,
            match_basis="same-artist-title",
        )
        identity = SimpleNamespace(
            candidates=(discovered,), error="", warnings=(),
            identity_status="invalid", identity_message="Tagged IDs conflict",
            recording_status="invalid", artist_status="invalid",
            friendly_artist=track.artist, friendly_title=track.title,
            focused_artist_mbid=selected_artist, used_fuzzy_search=True,
        )
        summary = SimpleNamespace(
            unresolved=0, installed=0, failed=0, selected=0, resolved=0,
            read_only=0,
        )
        persisted = []
        applications = []

        def record_application(*args, **kwargs):
            applications.append((args, kwargs))
            return kwargs["authority_validated"]

        with (
            mock.patch.object(
                scan.core,
                "compilation_manual_album_eligible",
                return_value=True,
                create=True,
            ),
            mock.patch.object(
                scan.core,
                "compilation_manual_track_eligible",
                return_value=(True, ""),
                create=True,
            ),
            mock.patch.object(
                scan.core,
                "compilation_mbids",
                side_effect=lambda value: {
                    part.strip().casefold()
                    for part in str(value or "").replace(",", ";").split(";")
                    if len(part.strip()) == 36 and part.count("-") == 4
                },
                create=True,
            ),
            mock.patch.object(
                scan.core,
                "compilation_completed_track_paths",
                return_value=set(),
                create=True,
            ),
            mock.patch.object(scan, "_manual_progress"),
            mock.patch.object(scan.core, "ui_cancelled", return_value=False),
            mock.patch.object(scan, "_manual_musicbrainz_options", return_value=object()),
            mock.patch.object(
                scan.core,
                "compilation_resolve_interactive_identity",
                return_value=identity,
                create=True,
            ),
            mock.patch.object(
                scan.core,
                "compilation_local_artwork_rows",
                return_value=[],
                create=True,
            ),
            mock.patch.object(
                scan,
                "_manual_choose_release",
                return_value=(
                    "selected-embed",
                    discovered,
                    {"webgui_artwork": {"image": "https://cover.example/front"}},
                ),
            ),
            mock.patch.object(
                scan.core,
                "compilation_release_candidate_from_discovery",
                return_value=discovered,
                create=True,
            ),
            mock.patch.object(
                scan.core,
                "compilation_release_from_candidate",
                return_value=scan.core.Release(
                    release_id,
                    "Ammonia Avenue",
                    "The Alan Parsons Project",
                    None,
                    None,
                ),
                create=True,
            ),
            mock.patch.object(
                scan.core,
                "compilation_resolve_release_id",
                side_effect=AssertionError("second release lookup is forbidden"),
                create=True,
            ) as exact_lookup,
            mock.patch.object(
                scan.core, "compilation_replace_embedded", create=True
            ),
            mock.patch.object(
                scan.core,
                "compilation_record_application",
                side_effect=record_application,
                create=True,
            ),
            mock.patch.object(scan.core, "emit_ui"),
            mock.patch.object(scan.core, "debug_log"),
        ):
            continued = scan.run_manual_compilation_album(
                SimpleNamespace(path=Path("Jaar Radio Top 2000")),
                [track],
                http=object(),
                config_file=Path("config.toml"),
                cfg={"mode": "write"},
                sources=[],
                cache=Path("cache"),
                format_order=["jpeg"],
                summary=summary,
                api_queried=set(),
                unresolved_items=[],
                state={},
                target_track_paths={str(track.path)},
                prepare_selected_artwork=lambda _request: (
                    b"artwork",
                    {"width": 1200, "height": 1200},
                    "jpeg",
                ),
                persist_track_authority=lambda _track, recording_id, artist_id: persisted.append(
                    (recording_id, artist_id)
                ),
                verify_embedded_artwork=lambda *_args: True,
                musicbrainz_results_first=True,
                selected_artist_name="The Alan Parsons Project",
                selected_artist_id=selected_artist,
            )

        self.assertTrue(continued)
        exact_lookup.assert_not_called()
        self.assertEqual(persisted, [(recording, selected_artist)])
        self.assertTrue(applications[0][1]["authority_validated"])
        self.assertEqual(track.recording_mbid, recording)
        self.assertEqual(track.artist_mbid, selected_artist)
        self.assertEqual(summary.installed, 1)
        self.assertEqual(summary.resolved, 1)
        self.assertEqual(summary.unresolved, 0)

    def test_musicbrainz_result_selection_preserves_comp_track_identity(self) -> None:
        target = SimpleNamespace(
            release_mbid="8f33a714-f8f6-4c8f-b6f3-8183f48c03bb",
            recording_mbid="e1efc38f-1f86-4c2c-bd90-df1e0796f789",
            recording_artist="10,000 Maniacs",
            release_artist="Various Artists",
            recording_title="Because the Night",
            release_title="Billboard Hot 100 Singles of 1994",
            release_date="1994",
            country="US",
            release_class="compilation",
            release_group_mbid="f65ab2b0-a008-4d26-86de-63e7dc4bfba8",
            score=100,
        )
        unrelated = SimpleNamespace(
            release_mbid="f4013a2e-7c96-492f-bf5a-8fa21af9cf02",
            recording_mbid="ff667552-2e7f-4d22-9168-7dcce06f9329",
            recording_artist="Other Performer",
            release_artist="Various Artists",
            recording_title="Other Track",
            release_title="Billboard Hot 100 Singles of 1994",
            release_date="1994",
            country="US",
            release_class="compilation",
            release_group_mbid="f65ab2b0-a008-4d26-86de-63e7dc4bfba8",
            score=85,
        )
        captured: dict[str, object] = {}

        def choose(_prompt: str, **context: object) -> str:
            captured.update(context)
            options = context["options"]
            assert isinstance(options, list)
            return str(
                next(
                    index
                    for index, option in enumerate(options, 1)
                    if option["recording_id"] == target.recording_mbid
                )
            )

        with mock.patch.object(scan.core, "read_input", side_effect=choose):
            decision, selected, changes = scan._manual_choose_release(
                [unrelated, target],
                authority={
                    "artist_id": "291dcfb8-b31c-496a-905b-9955509d75b6",
                    "release_id": "",
                    "recording_id": target.recording_mbid,
                },
                friendly={
                    "artist": "10,000 Maniacs",
                    "album": "Billboard Hot 100 Singles of 1994",
                    "track": "Because the Night",
                },
            )

        self.assertEqual(decision, "selected")
        self.assertIs(selected, target)
        self.assertEqual(changes, {})
        self.assertEqual(captured["kind"], "musicbrainz-results")
        self.assertEqual(captured["authority"]["artist"], "10,000 Maniacs")
        matching = next(
            option
            for option in captured["options"]
            if option["recording_id"] == target.recording_mbid
        )
        self.assertEqual(matching["recording_artist"], "10,000 Maniacs")
        self.assertEqual(matching["track"], "Because the Night")
        self.assertEqual(
            matching["title"], "Billboard Hot 100 Singles of 1994"
        )
        self.assertEqual(
            matching["musicbrainz_url"],
            "https://musicbrainz.org/release/" + target.release_mbid,
        )

    def test_musicbrainz_result_navigation_and_authority_actions_are_track_scoped(self) -> None:
        result = SimpleNamespace(
            release_mbid="8f33a714-f8f6-4c8f-b6f3-8183f48c03bb",
            recording_mbid="e1efc38f-1f86-4c2c-bd90-df1e0796f789",
            recording_artist="10,000 Maniacs",
            release_artist="Various Artists",
            recording_title="Because the Night",
            release_title="Billboard Hot 100 Singles of 1994",
            release_date="1994",
            country="US",
            release_class="compilation",
            release_group_mbid="f65ab2b0-a008-4d26-86de-63e7dc4bfba8",
            score=100,
        )
        edited = {
            "action": "manual-authority-query",
            "artist_id": "291dcfb8-b31c-496a-905b-9955509d75b6",
            "release_id": result.release_mbid,
            "recording_id": result.recording_mbid,
            "edited": "all",
        }
        for response, expected, expected_changes in (
            ("b", "unchanged", {}),
            ("__manual_candidates__", "back-candidates", {}),
            (json.dumps(edited), "requery", {
                "artist_id": edited["artist_id"],
                "recording_id": edited["recording_id"],
                "edited": "all",
            }),
        ):
            with self.subTest(response=response), mock.patch.object(
                scan.core, "read_input", return_value=response
            ):
                decision, selected, changes = scan._manual_choose_release([result])
            self.assertEqual(decision, expected)
            self.assertIsNone(selected)
            self.assertEqual(changes, expected_changes)

    def test_manual_escape_returns_album_exit_decision(self) -> None:
        with (
            mock.patch.object(scan, "render_candidate_table"),
            mock.patch.object(
                scan.core,
                "read_input",
                return_value="__manual_album_exit__",
            ),
        ):
            decision, candidate, changes = scan._manual_choose_candidate(
                [], {}, ["jpeg"]
            )
        self.assertEqual(decision, "exit-album")
        self.assertIsNone(candidate)
        self.assertEqual(changes, {})

    def test_structured_authority_edit_returns_requery_decision(self) -> None:
        payload = {
            "action": "manual-authority-query",
            "artist_id": "291dcfb8-b31c-496a-905b-9955509d75b6",
            "release_id": "",
            "recording_id": "59a0c68f-ec68-418d-a29a-fa54a7d9aea9",
            "edited": "recording",
        }
        with (
            mock.patch.object(scan, "render_candidate_table"),
            mock.patch.object(
                scan.core,
                "read_input",
                return_value=json.dumps(payload),
            ),
        ):
            decision, candidate, changes = scan._manual_choose_candidate(
                [], {}, ["jpeg"]
            )
        self.assertEqual(decision, "requery")
        self.assertIsNone(candidate)
        self.assertEqual(changes["edited"], "recording")
        self.assertEqual(changes["recording_id"], payload["recording_id"])

    def test_m_opens_text_discovery_and_escape_can_restore_cached_results(self) -> None:
        for response, has_results, expected in (
            ("m", False, "discover"),
            ("m", True, "mb-results"),
            ("__manual_mb_results__", True, "mb-results"),
        ):
            with (
                mock.patch.object(scan, "render_candidate_table"),
                mock.patch.object(scan.core, "read_input", return_value=response),
            ):
                decision, candidate, changes = scan._manual_choose_candidate(
                    [], {}, ["jpeg"], has_musicbrainz_results=has_results
                )
            self.assertEqual(decision, expected)
            self.assertIsNone(candidate)
            self.assertEqual(changes, {})

    def test_revisited_release_restores_candidates_without_provider_work(self) -> None:
        release = scan.core.Release(
            "5d05694f-2b0f-427e-9df8-78dbc0983681",
            "Greatest Hits 19...",
            "Jimmy Clanton",
            None,
            None,
        )
        candidate = mock.Mock(width=1200, height=1200)
        state: dict[str, object] = {}
        diagnostics = [("amazon", "temporary diagnostic")]
        with (
            mock.patch.object(
                scan.core,
                "discover_all",
                return_value=([mock.Mock()], list(diagnostics)),
            ) as discover,
            mock.patch.object(
                scan.core,
                "download_candidates",
                return_value=([candidate], []),
            ) as download,
            mock.patch.object(
                scan,
                "_candidate_resolution_label",
                return_value="1200x1200",
            ),
            mock.patch.object(scan.core, "formats", return_value=["jpeg"]),
        ):
            first = scan._manual_remote_candidates(
                mock.Mock(),
                mock.Mock(),
                {},
                release,
                ["amazon"],
                mock.Mock(),
                set(),
                state,
            )
            second = scan._manual_remote_candidates(
                mock.Mock(),
                mock.Mock(),
                {},
                release,
                ["amazon"],
                mock.Mock(),
                set(),
                state,
            )

        self.assertEqual(first, second)
        self.assertEqual(first, ([candidate], diagnostics))
        discover.assert_called_once()
        download.assert_called_once()
        self.assertTrue(download.call_args.kwargs["clean_first"])
        self.assertEqual(
            state["release_resolutions"][release.mbid],
            "1200x1200",
        )


if __name__ == "__main__":
    unittest.main()
