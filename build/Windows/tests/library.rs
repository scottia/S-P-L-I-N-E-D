use splined_core::{embedded_artwork, library::*, review_storage::Storage};
use std::fs;

#[test]
fn isolated_setup_and_restart() -> Result<()> {
    let tmp = tempfile::tempdir()?;
    let root = tmp.path();
    let music = root.join("music");
    fs::create_dir(&music)?;
    assert!(Storage::new(root.join("v2_common/v4_common")).is_err());
    let store = Storage::new(root.join("v4_common"))?;
    let mut cfg = Setup::create(&store, music.clone())?;
    assert!(!store.root().join("_db/postgres").exists());
    assert!(store.path("pgdata").is_err());
    assert!(Setup::create(&store, music).is_err());
    drop(open(&store, &cfg)?);
    let restored = Setup::load(&store)?;
    assert!(choices(&open(&store, &restored)?, &restored)?.is_empty());
    cfg.installation = "a".repeat(32);
    assert!(open(&store, &cfg).is_err());
    let db_path = store.path("sqlite")?.join("workspace-v4.sqlite");
    let unrelated = [1u8; 96];
    fs::write(&db_path, unrelated)?;
    assert!(open(&store, &restored).is_err());
    assert_eq!(fs::read(db_path)?, unrelated);
    Ok(())
}

fn track() -> Vec<u8> {
    let mut contents =
        b"ID3\x04\x00\x00\x00\x00\x00\x10TIT2\x00\x00\x00\x06\x00\x00\x03Title".to_vec();
    for _ in 0..8 {
        contents.extend_from_slice(&[0xff, 0xfb, 0x90, 0x64]);
        contents.extend_from_slice(&[0; 413]);
    }
    contents
}

#[test]
fn standalone_and_projected_comp_reviews() -> Result<()> {
    let tmp = tempfile::tempdir()?;
    let store = Storage::new(tmp.path().join("v4_common"))?;
    let music = tmp.path().join("music");
    fs::create_dir_all(music.join("Compilations"))?;
    fs::create_dir_all(music.join("Album"))?;
    let source = music.join("Album/a.mp3");
    let target = music.join("Compilations/b.mp3");
    fs::write(&source, track())?;
    fs::write(&target, track())?;
    let cover = music.join("Album/cover.png");
    image::DynamicImage::new_rgb8(64, 64).save(&cover)?;
    let mut cfg = Setup::create(&store, music)?;
    cfg.side = 64;
    let mut db = open(&store, &cfg)?;
    assert_eq!(refresh(&mut db, &cfg)?, 2);
    let rows = choices(&db, &cfg)?;
    assert!(rows[0].comp && rows[0].cover.is_empty());
    assert_eq!(rows[1].cover, "Album/cover.png");
    let input = store.path("config_windows")?.join("navidrome.jsonl");
    let mut rows = String::new();
    for (path, id) in [("Album/a.mp3", "one"), ("Compilations/b.mp3", "two")] {
        rows.push_str(&serde_json::json!({"path":path,"album_id":id,"track_id":id,"artist":"Test","title":"Title","album":"Same title","recording":"aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa","release_id":"","compilation":false,"credits":["one","two"],"participants":{}}).to_string());
        rows.push('\n');
    }
    cfg.navidrome = "test:1".into();
    fs::write(store.config_file()?, toml::to_string(&cfg)?)?;
    fs::write(
        &input,
        format!("{rows}{{\"count\":2,\"scope\":\"test:1\"}}\n"),
    )?;
    refresh(&mut db, &cfg)?;
    let choice = choices(&db, &cfg)?[0].clone();
    assert_eq!(choice.album_key, "nd:test:1:one");
    let published = |db: &rusqlite::Connection| {
        db.query_row(
            "SELECT active_generation_id FROM catalog_index_state",
            [],
            |r| r.get::<_, String>(0),
        )
    };
    let original = published(&db)?;
    let wrong = rows.replace("Album/a.mp3", "Album/not-indexed.mp3");
    fs::write(
        &input,
        format!("{wrong}{{\"count\":2,\"scope\":\"test:1\"}}\n"),
    )?;
    assert!(refresh(&mut db, &cfg).is_err());
    assert_eq!(published(&db)?, original);
    assert_eq!(choices(&db, &cfg)?[0], choice);
    fs::write(&input, &rows)?;
    assert!(refresh(&mut db, &cfg).is_err());
    assert_eq!(choices(&db, &cfg)?[0].cover, "Album/cover.png");
    let review = Review::prepare(&cfg, choice.clone())?;
    image::DynamicImage::new_rgb8(80, 80).save(&cover)?;
    assert!(review.save(&db, &cfg).is_err());
    assert_eq!(fs::read(&target)?, track());
    let review = Review::prepare(&cfg, choice)?;
    review.save(&db, &cfg)?;
    assert!(embedded_artwork::embedded_front_matches(
        &target,
        &review.image
    )?);
    assert_eq!(fs::read(source)?, track());
    fs::write(cfg.music.join("Compilations/c.mp3"), track())?;
    fs::remove_file(cover)?;
    let third = rows
        .lines()
        .nth(1)
        .unwrap()
        .replace("b.mp3", "c.mp3")
        .replace("\"track_id\":\"two\"", "\"track_id\":\"three\"");
    fs::write(
        &input,
        format!("{rows}{third}\n{{\"count\":3,\"scope\":\"test:1\"}}\n"),
    )?;
    assert_eq!(refresh(&mut db, &cfg)?, 3);
    let fallback = choices(&db, &cfg)?
        .into_iter()
        .find(|c| c.target.ends_with("c.mp3"))
        .unwrap();
    assert_eq!(Review::prepare(&cfg, fallback.clone())?.image, review.image);
    fs::write(&target, track())?;
    assert!(Review::prepare(&cfg, fallback).is_err());
    Ok(())
}

#[test]
fn existing_workspace_keeps_index_and_shares_queue_across_refresh() -> Result<()> {
    use splined_core::{embed_queue, media_database};
    let tmp = tempfile::tempdir()?;
    let store = Storage::new(tmp.path().join("v4_common"))?;
    let music = tmp.path().join("Music");
    let album = music.join("Album");
    fs::create_dir_all(&album)?;
    fs::write(album.join("track.mp3"), track())?;
    let cfg = Setup::create(&store, music)?;
    let path = media_database::database_path(store.path("sqlite")?);
    let identity = |db: &rusqlite::Connection| {
        db.query_row(
            "SELECT active_generation_id,track_key FROM catalog_index_state CROSS JOIN tracks",
            [],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
        )
    };
    let original;
    {
        let mut db = open(&store, &cfg)?;
        assert_eq!(refresh(&mut db, &cfg)?, 1);
        original = identity(&db)?;
        // Simulate a populated v4 catalog from a pre-consolidation build.
        db.execute_batch(
            "DROP TABLE navidrome_links; DROP TABLE installation; DROP TABLE embed_jobs;",
        )?;
    }
    let id = embed_queue::enqueue(
        &path,
        &album,
        "album",
        b"fixture",
        1200,
        (1800, 1800),
        1,
        ("", "", ""),
    )?;
    let mut db = open(&store, &cfg)?;
    assert_eq!(identity(&db)?, original);
    assert_eq!(choices(&db, &cfg)?.len(), 1);
    assert_eq!(
        db.query_row("SELECT id FROM embed_jobs", [], |r| r.get::<_, i64>(0))?,
        id
    );
    assert_eq!(refresh(&mut db, &cfg)?, 1);
    assert_eq!(embed_queue::list(&path)?[0].id, id);
    let mut native = splined_core::config::Config::default();
    native.scan.cache_dir = store.path("sqlite")?.display().to_string();
    let error = media_database::reset_media_database(&native).unwrap_err();
    assert!(error.contains("pending embedding jobs"), "{error}");
    assert_eq!(embed_queue::list(&path)?[0].id, id);
    assert_eq!(
        db.query_row("PRAGMA integrity_check", [], |r| r.get::<_, String>(0))?,
        "ok"
    );
    assert_eq!(
        fs::read_dir(path.parent().unwrap())?
            .flatten()
            .filter(|f| f.path().extension().is_some_and(|e| e == "sqlite"))
            .count(),
        1
    );
    Ok(())
}

#[test]
fn native_index_supplies_local_matches_and_comp_progress_without_another_scan() -> Result<()> {
    use splined_core::{
        config::{Config, Mode},
        media_database,
    };
    fn tagged(artist_id: &str) -> Vec<u8> {
        let mut frames = vec![];
        for (name, text) in [
            ("TIT2", "Title"),
            ("TPE1", "Artist"),
            (
                "TXXX",
                "MusicBrainz Track Id\0aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa",
            ),
            ("TXXX", &format!("MusicBrainz Artist Id\0{artist_id}")),
        ] {
            frames.extend_from_slice(name.as_bytes());
            frames.extend_from_slice(&[0, 0, 0, text.len() as u8 + 1, 0, 0, 3]);
            frames.extend_from_slice(text.as_bytes());
        }
        let mut bytes = b"ID3\x04\x00\x00\x00\x00".to_vec();
        bytes.extend_from_slice(&[(frames.len() >> 7) as u8, (frames.len() & 127) as u8]);
        bytes.extend(frames);
        bytes.extend_from_slice(&track()[26..]);
        bytes
    }
    let tmp = tempfile::tempdir()?;
    let store = Storage::new(tmp.path().join("v4_common"))?;
    let music = tmp.path().join("music");
    let album = music.join("Album");
    let comp = music.join("Compilations");
    fs::create_dir_all(&album)?;
    fs::create_dir_all(&comp)?;
    let data = tagged("bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb");
    fs::write(album.join("source.mp3"), &data)?;
    fs::write(comp.join("target.mp3"), &data)?;
    fs::write(
        comp.join("different.mp3"),
        tagged("cccccccc-cccc-4ccc-cccc-cccccccccccc"),
    )?;
    image::DynamicImage::new_rgb8(64, 64).save(album.join("cover.png"))?;
    let mut config = Config::default();
    config.apply_storage(&splined_core::storage::Storage::new(store.root())?);
    config.library.music_library = music.to_string_lossy().into_owned();
    config.output.embedded_thumbnail_size = 300;
    let path = store.path("config_windows")?.join("workspace.toml");
    fs::create_dir_all(path.parent().unwrap())?;
    fs::write(&path, toml::to_string(&config)?)?;
    media_database::media_snapshot(&config, true)?;
    let setup = Setup::load(&store)?;
    let db = open(&store, &setup)?;
    let rows = choices(&db, &setup)?;
    assert_eq!(rows.len(), 3);
    assert!(rows[0].target.ends_with("different.mp3") && rows[0].cover.is_empty());
    assert_eq!(rows[1].cover, "Album/cover.png");
    let review = Review::prepare(&setup, rows[1].clone())?;
    assert!(review.save(&db, &setup).is_err());
    assert_eq!(fs::read(comp.join("target.mp3"))?, data);
    config.mode = Mode::Write;
    fs::write(path, toml::to_string(&config)?)?;
    review.save(&db, &Setup::load(&store)?)?;
    assert_eq!(
        db.query_row("SELECT outcome FROM compilation_track_artwork", [], |r| {
            r.get::<_, String>(0)
        })?,
        "embedded-replaced"
    );
    assert_eq!(
        db.query_row(
            "SELECT completed_tracks,total_tracks FROM compilation_album_progress",
            [],
            |r| Ok((r.get::<_, i64>(0)?, r.get::<_, i64>(1)?))
        )?,
        (1, 2)
    );
    Ok(())
}

#[test]
fn navidrome_import_keeps_primary_and_ordered_guests() -> Result<()> {
    let tmp = tempfile::tempdir()?;
    let store = Storage::new(tmp.path().join("v4_common"))?;
    let music = tmp.path().join("music");
    let mut rows = String::new();
    for (folder, id) in [("Album", "record"), ("Compilations", "comp")] {
        fs::create_dir_all(music.join(folder))?;
        let path = format!("{folder}/song.mp3");
        fs::write(music.join(&path), track())?;
        let row = serde_json::json!({
            "path":path, "album_id":id, "track_id":id, "artist":"A • Guest", "title":"Title",
            "album":"Same title", "recording":"aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa",
            "release_id":"", "compilation":false, "credits":["A","Guest"],
            "participants":{"artist_id":"A","album_artist_id":"Owner",
            "roles":{"artist":[{"id":"A"},{"id":"Guest"}],"albumartist":[{"id":"Owner"},{"id":"Guest"}]}}
        });
        rows.push_str(&format!("{row}\n"));
    }
    image::DynamicImage::new_rgb8(64, 64).save(music.join("Album/cover.png"))?;
    let mut cfg = Setup::create(&store, music.clone())?;
    cfg.navidrome = "house:1".into();
    cfg.navidrome_api = true;
    fs::write(store.config_file()?, toml::to_string(&cfg)?)?;
    let input = store.config_file()?.with_file_name("navidrome.jsonl");
    let footer = serde_json::json!({"scope":"house:1","count":2,
        "sha256":splined_core::review_storage::sha256_hex(rows.as_bytes()),
        "artists":{"A":{"name":"A","roles":["artist"]},"Guest":{"name":"Guest","roles":["artist"]},
            "Owner":{"name":"Owner","roles":["albumartist"]}}});
    fs::write(&input, format!("{rows}{footer}\n"))?;
    let mut db = open(&store, &cfg)?;
    for _ in 0..2 {
        assert_eq!(refresh(&mut db, &cfg)?, 2);
        assert_eq!(choices(&db, &cfg)?[0].album_key, "nd:house:1:record");
        assert_eq!(
            db.query_row(
                "SELECT credits FROM navidrome_links WHERE track_key='comp'",
                [],
                |r| r.get::<_, String>(0)
            )?,
            r#"["A","Guest"]"#
        );
    }
    let mut config = splined_core::config::Config::default();
    config.apply_storage(&splined_core::storage::Storage::new(store.root())?);
    config.library.music_library = music.to_string_lossy().into_owned();
    let snapshot = splined_core::media_database::media_snapshot(&config, false)?;
    let library = splined_core::application::LibraryState::from_snapshot(snapshot)?;
    let directory = library.navidrome_directory.as_ref().unwrap();
    assert_eq!(directory.ids.len(), 1);
    assert_eq!(directory.ids["A"], "A");
    assert!(directory.albums["Guest"].contains("nd:house:1:comp"));
    // A track's secondary album credit is still a guest on another artist's album.
    assert!(
        library
            .catalog_artist_appearances("Guest")
            .featured_album_keys
            .contains("nd:house:1:record")
    );
    assert!(directory.owners["Owner"].contains("nd:house:1:record"));
    assert!(!directory.owners.contains_key("Guest"));
    assert!(
        !library
            .catalog_artist_appearances("Owner")
            .featured_album_keys
            .contains("nd:house:1:record")
    );
    let target = music.join("Compilations/song.mp3");
    let local = splined_core::navidrome_library::local_covers(&config, &target, "")?;
    assert_eq!(local[0].cover_path, music.join("Album/cover.png"));
    assert!(splined_core::navidrome_library::local_covers(&config, &target, "wrong")?.is_empty());
    let album = library.albums.iter().find(|entry| entry.snapshot.album_key == "nd:house:1:record").unwrap();
    let files = library.imported_album_files(album).unwrap();
    assert_eq!(files, vec![music.join("Album/song.mp3")]);
    let cover = music.join("Album/cover.png");
    splined_core::embedded_artwork::replace_embedded_front(&files[0], &fs::read(&cover)?)?;
    let original = fs::read(&files[0])?;
    let status = || db.query_row("SELECT status FROM albums WHERE album_key='nd:house:1:record'", [],
        |row| row.get::<_,String>(0));
    let initial = status()?;
    for mode in [splined_core::config::Mode::Read, splined_core::config::Mode::Write] {
        config.mode = mode;
        assert!(splined_core::embedded_artwork::front_artwork_at_size(&files[0],64,true).is_ok());
        splined_core::media_database::record_verified_artist_album(
            &config, &album.snapshot.album_key, &music.join("Album"), &cover, &files)?;
        assert_eq!(status()?, if mode == splined_core::config::Mode::Read { initial.as_str() } else { "processed" });
        assert_eq!(fs::read(&files[0])?, original);
    }
    // A manual choice belongs to the Navidrome album key, even when titles coincide.
    use splined_core::media_database::{media_snapshot, save_album_category_override};
    let key = "nd:house:1:record";
    config.library.various_artist_path = music.join("Album").to_string_lossy().into_owned();
    let check_category = |refresh, category: &str| -> Result<()> {
        let snapshot = media_snapshot(&config, refresh)?;
        let mut restored = splined_core::application::LibraryState::from_snapshot(snapshot)?;
        restored.configure_library_categories(&config);
        let album = restored.albums.iter().find(|a| a.snapshot.album_key == key).unwrap();
        assert_eq!(restored.album_category_dialog(key).unwrap().1, category);
        assert_eq!(restored.is_curated_fallback(album), category == "fallback");
        assert!(restored.album_category_dialog("nd:house:1:comp").unwrap().1.is_empty());
        Ok(())
    };
    save_album_category_override(&config, key, "fallback")?;
    check_category(false, "fallback")?;
    let updated = rows.replace("Same title", "Updated album title");
    let mut updated_footer = footer.clone();
    updated_footer["sha256"] = splined_core::review_storage::sha256_hex(updated.as_bytes()).into();
    fs::write(&input, format!("{updated}{updated_footer}\n"))?;
    check_category(true, "fallback")?;
    save_album_category_override(&config, key, "")?;
    check_category(false, "")?;
    fs::write(&input, rows)?;
    assert!(refresh(&mut db, &cfg).is_err());
    assert_eq!(choices(&db, &cfg)?[0].album_key, "nd:house:1:record");
    assert_eq!(fs::read(music.join("Compilations/song.mp3"))?, track());
    Ok(())
}

#[test]
fn navidrome_comp_uses_song_evidence_and_verified_pictures() -> Result<()> {
    use splined_core::{media_database, navidrome_library, scan_tags};
    let tmp = tempfile::tempdir()?;
    let store = Storage::new(tmp.path().join("v4_common"))?;
    let music = tmp.path().join("music");
    let mut rows = String::new();
    for (id, title, duration, credit) in [
        ("Album", "Title?", 296.2, "A"),
        ("First", "Title", 296.0, "A"),
        ("Second", "Title!", 296.0, "A"),
        ("DifferentLength", "Title", 285.0, "A"),
        ("Edit", "Title (Radio Edit)", 296.0, "A"),
        ("Other", "Title", 296.0, "B"),
        ("Live", "Title (live)", 296.0, "A"),
    ] {
        fs::create_dir_all(music.join(id))?;
        let path = format!("{id}/song.mp3");
        let mut bytes = track();
        let artist = b"TPE1\x00\x00\x00\x07\x00\x00\x03Artist";
        bytes[9] += artist.len() as u8;
        bytes.splice(26..26, artist.iter().copied());
        fs::write(music.join(&path), bytes)?;
        let mut row = serde_json::json!({
            "path":path, "album_id":id, "track_id":id, "artist":"Artist", "title":title,
            "album":id, "recording":if id=="Album" {"aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"} else {""},
            "release_id":"", "compilation":id!="Album", "credits":[credit],
            "participants":{"artist_id":credit,"album_artist_id":"Owner","duration":duration,
            "roles":{"artist":[{"id":credit}],"albumartist":[{"id":"Owner"}]}}
        });
        if id == "First" {
            row["participants"]
                .as_object_mut()
                .unwrap()
                .remove("duration");
        }
        rows.push_str(&format!("{row}\n"));
    }
    let cover = music.join("Album/cover.png");
    image::DynamicImage::new_rgb8(64, 64).save(&cover)?;
    let target = music.join("First/song.mp3");
    let picture = fs::read(&cover)?;
    embedded_artwork::replace_embedded_front(&target, &picture)?;
    let original = fs::read(&target)?;
    let mut cfg = Setup::create(&store, music.clone())?;
    cfg.navidrome = "house:1".into();
    cfg.navidrome_api = true;
    fs::write(store.config_file()?, toml::to_string(&cfg)?)?;
    let footer = serde_json::json!({"scope":"house:1","count":7,
        "sha256":splined_core::review_storage::sha256_hex(rows.as_bytes()),
        "artists":{"A":{"name":"A","roles":["artist"]},"B":{"name":"B","roles":["artist"]},
            "Owner":{"name":"Owner","roles":["albumartist"]}}});
    fs::write(
        store.config_file()?.with_file_name("navidrome.jsonl"),
        format!("{rows}{footer}\n"),
    )?;
    let mut db = open(&store, &cfg)?;
    assert_eq!(refresh(&mut db, &cfg)?, 7);
    let mut config = splined_core::config::Config::default();
    config.apply_storage(&splined_core::storage::Storage::new(store.root())?);
    config.library.music_library = music.to_string_lossy().into_owned();
    assert_eq!(
        choices(&db, &cfg)?
            .iter()
            .filter(|c| c.comp && !c.cover.is_empty())
            .count(),
        3
    );
    let local =
        |id: &str| navidrome_library::local_covers(&config, &music.join(id).join("song.mp3"), "");
    assert_eq!(local("First")?[0].cover_path, cover);
    assert_eq!(local("DifferentLength")?[0].cover_path, cover);
    // Simulate both older imports. One had no key, the other used duration.
    db.execute_batch(
        "DROP INDEX idx_nav_song_title;
        CREATE INDEX idx_nav_song ON navidrome_links(json_extract(participants,'$.song_key'));
        UPDATE navidrome_links SET participants=json_remove(participants,'$.song_key');
        UPDATE navidrome_links SET participants=json_set(participants,'$.song_key','old-key')
        WHERE track_key='Album';",
    )?;
    drop(db);
    let db = open(&store, &cfg)?;
    assert_eq!(local("First")?[0].cover_path, cover);
    assert_eq!(local("DifferentLength")?[0].cover_path, cover);
    for id in ["Edit", "Other", "Live"] {
        assert!(local(id)?.is_empty());
    }
    let mut evidence = scan_tags::read_local_track_evidence(&target)?;
    assert_eq!(evidence.artist, "Artist");
    assert!(navidrome_library::corroborates(&config, &evidence)?);
    let verified = embedded_artwork::front_artwork_at_size(&target, 64, true)?;
    media_database::record_checked_compilation_artwork(
        &config,
        "nd:house:1:First",
        target.parent().unwrap(),
        &target,
        Some(("", "")),
        &verified,
        true,
    )?;
    assert_eq!(fs::read(&target)?, original);
    let saved = media_database::recorded_comp_digests(&config)?;
    let key = target.to_string_lossy().replace('\\', "/").to_ascii_lowercase();
    assert_eq!(embedded_artwork::verified_front_metadata(&target,64,Some(&saved[&key]))?,
        Some((64,64,verified.len() as u64)));
    assert!(
        media_database::completed_compilation_track_paths(
            &config,
            target.parent().unwrap(),
            &[(target.clone(), String::new(), String::new())]
        )?
        .contains(&target)
    );
    let matches = local("Second")?;
    assert_eq!(matches.len(), 2);
    assert_eq!(matches[0].cover_path, cover);
    assert!(matches[1].curated_compilation);
    db.execute("UPDATE navidrome_links SET participants=json_remove(participants,'$.song_key') WHERE track_key='Album'",[])?;
    evidence.path = music.join("Second/song.mp3");
    assert!(navidrome_library::corroborates(&config, &evidence)?);
    fs::write(&target, track())?;
    assert!(!navidrome_library::corroborates(&config, &evidence)?);
    assert!(local("Second")?.is_empty());
    Ok(())
}
