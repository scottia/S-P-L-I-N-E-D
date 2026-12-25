use serde_json::{Value, json};
use splined_core::{embedded_artwork, library::*, review_storage::Storage};
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::sync::{Arc, Mutex};

struct Server {
    address: SocketAddr,
    songs: Arc<Mutex<Vec<Value>>>,
    requests: Arc<Mutex<Vec<String>>>,
    fail_once: Arc<Mutex<Option<usize>>>,
    worker: Option<std::thread::JoinHandle<()>>,
}

impl Drop for Server {
    fn drop(&mut self) {
        drop(TcpStream::connect(self.address));
        self.worker.take().unwrap().join().unwrap();
    }
}

impl Server {
    fn start(store: &Storage, artists: &[&str], songs: Vec<Value>) -> Result<Self> {
        let socket = TcpListener::bind("127.0.0.1:0")?;
        let address = socket.local_addr()?;
        let dir = store.path("credentials_windows")?;
        fs::create_dir_all(&dir)?;
        fs::write(
            dir.join("navidrome.json"),
            json!({"server_url":format!("http://{address}"),
            "username":"fixture","password":"fixture","auth_method":"password"})
            .to_string(),
        )?;
        let artists: Vec<_> = artists
            .iter()
            .map(|id| json!({"id":id,"name":id,"roles":["artist"],"albumCount":997}))
            .collect();
        let songs = Arc::new(Mutex::new(songs));
        let requests = Arc::new(Mutex::new(Vec::new()));
        let fail_once = Arc::new(Mutex::new(None));
        let failure = Arc::clone(&fail_once);
        let data = Arc::clone(&songs);
        let calls = Arc::clone(&requests);
        let worker = std::thread::spawn(move || {
            for stream in socket.incoming() {
                let mut stream = stream.unwrap();
                let mut input = BufReader::new(&stream);
                let mut line = String::new();
                if input.read_line(&mut line).unwrap() == 0 {
                    break;
                }
                let url = url::Url::parse(&format!(
                    "http://localhost{}",
                    line.split_whitespace().nth(1).unwrap()
                ))
                .unwrap();
                let query = url
                    .query_pairs()
                    .collect::<std::collections::HashMap<_, _>>();
                let mut bytes = 0usize;
                let mut bearer = false;
                for header in input.by_ref().lines() {
                    let header = header.unwrap().to_ascii_lowercase();
                    if header.is_empty() {
                        break;
                    }
                    if let Some(s) = header.strip_prefix("content-length: ") {
                        bytes = s.parse().unwrap();
                    }
                    if header == "x-nd-authorization: bearer native" {
                        bearer = true;
                    }
                }
                let mut body = vec![0; bytes];
                input.read_exact(&mut body).unwrap();
                let method = url
                    .path()
                    .trim_start_matches("/rest/")
                    .trim_end_matches(".view");
                calls.lock().unwrap().push(method.to_owned());
                let rows = data.lock().unwrap();
                let response=match method {
                    "/auth/login" => {
                        assert_eq!(serde_json::from_slice::<Value>(&body).unwrap()["username"],"fixture");
                        json!({"token":"native"})
                    }
                    "/api/song" => {
                        assert!(bearer);
                        assert_eq!(query["library_id"],"1");
                        assert_eq!(query["_sort"],"id");
                        let start=query["_start"].parse::<usize>().unwrap();
                        let limit=query["_end"].parse::<usize>().unwrap()-start;
                        assert!((1..=500).contains(&limit));
                        let mut retry = failure.lock().unwrap();
                        let descending=query["_order"]=="DESC";
                        if descending && *retry == Some(start) {
                            *retry = None;
                            write!(stream, "HTTP/1.1 500 Internal Server Error\r\nConnection: close\r\nContent-Length: 0\r\n\r\n").unwrap();
                            continue;
                        }
                        if descending {
                            json!(rows.iter().rev().skip(start).take(limit.min(2)).collect::<Vec<_>>())
                        } else {
                            json!(rows.iter().skip(start).take(limit.min(2)).collect::<Vec<_>>())
                        }
                    }
                    _ => {
                        assert!(!bearer);
                        assert_eq!(query["u"],"fixture");
                        let mut value=match method {
                            "ping"=> json!({"type":"navidrome","openSubsonic":true}),
                            "getOpenSubsonicExtensions"=>json!({}),
                            "getMusicFolders"=>json!({"musicFolders":{"musicFolder":[{"id":"1","name":"Music"}]}}),
                            "startScan"|"getScanStatus"=>json!({"scanStatus":{"scanning":false,"lastScan":"now","count":rows.len()}}),
                            "search3"=>{
                                assert_eq!(query["musicFolderId"],"1");
                                assert_eq!(query["query"],"\"\"");
                                let offset=query["artistOffset"].parse::<usize>().unwrap();
                                json!({"searchResult3":{"artist":artists.iter().skip(offset).take(2).collect::<Vec<_>>()}})
                            }
                            _=> panic!("Unexpected request: {method}")
                        };
                        value["status"]=json!("ok");
                        json!({"subsonic-response":value})
                    }
                }.to_string();
                write!(stream,"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/json\r\nX-Total-Count: {}\r\nContent-Length: {}\r\n\r\n{}",rows.len(),response.len(),response).unwrap();
            }
        });
        Ok(Self {
            address,
            worker: Some(worker),
            songs,
            requests,
            fail_once,
        })
    }
}

fn song(id: &str, path: &str, primary: &str, owner: &str) -> Value {
    json!({
        "id":id, "libraryId":1,"path":path, "albumId":id, "artistId":primary, "albumArtistId":owner,
        "artist":primary,"album":"Same title","title":"Title","mbzRecordingID":"aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa",
        "participants":{"artist":[{"id":primary}],"albumartist":[{"id":owner}]}
    })
}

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
    // Standalone and connected workspaces have separate installation identities.
    drop(db);
    let store = Storage::new(tmp.path().join("live/v4_common"))?;
    let mut cfg = Setup::create(&store, cfg.music)?;
    cfg.side = 64;
    cfg.navidrome = "test:1".into();
    cfg.navidrome_api = true;
    fs::write(store.config_file()?, toml::to_string(&cfg)?)?;
    let mut db = open(&store, &cfg)?;
    let api = Server::start(
        &store,
        &["one", "two"],
        vec![
            song("one", "Album/a.mp3", "one", "one"),
            song("two", "Compilations/b.mp3", "one", "two"),
        ],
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
    api.songs.lock().unwrap()[0]["path"] = json!("Album/not-indexed.mp3");
    assert!(refresh(&mut db, &cfg).is_err());
    assert_eq!(published(&db)?, original);
    assert_eq!(choices(&db, &cfg)?[0], choice);
    api.songs.lock().unwrap()[0]["path"] = json!("Album/a.mp3");
    api.songs.lock().unwrap()[0]["libraryId"] = json!(2);
    assert!(refresh(&mut db, &cfg).is_err());
    assert_eq!(published(&db)?, original);
    api.songs.lock().unwrap()[0]["libraryId"] = json!(1);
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
    api.songs
        .lock()
        .unwrap()
        .push(song("three", "Compilations/c.mp3", "one", "two"));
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
fn live_library_retries_one_page_and_reopens_the_last_complete_import() -> Result<()> {
    use splined_core::{application::LibraryState, media_database, navidrome_library};
    let tmp = tempfile::tempdir()?;
    let store = Storage::new(tmp.path().join("v4_common"))?;
    let music = tmp.path().join("music");
    let mut rows = Vec::new();
    for (id, artist, owner) in [
        ("a", "Owner", "Owner"),
        ("b", "Guest", "Owner"),
        ("c", "Other", "Other"),
    ] {
        fs::create_dir_all(music.join(id))?;
        let path = format!("{id}/song.mp3");
        fs::write(music.join(&path), track())?;
        rows.push(song(id, &path, artist, owner));
    }
    rows[1]["albumId"] = json!("a");
    let mut cfg = Setup::create(&store, music.clone())?;
    cfg.navidrome = "house:1".into();
    cfg.navidrome_api = true;
    fs::write(store.config_file()?, toml::to_string(&cfg)?)?;
    let api = Server::start(&store, &["Owner", "Guest", "Other"], rows)?;
    *api.fail_once.lock().unwrap() = Some(0);
    let mut config = splined_core::config::Config::default();
    config.apply_storage(&splined_core::storage::Storage::new(store.root())?);
    config.library.music_library = music.to_string_lossy().into_owned();
    let snapshot = media_database::media_snapshot(&config, false)?;
    let state = LibraryState::from_snapshot(snapshot)?;
    let directory = state.navidrome_directory.as_ref().unwrap();
    assert_eq!(directory.ids.len(), 3);
    assert_eq!(directory.owners.len(), 2);
    assert_eq!(directory.owners["Owner"].len(), 1);
    assert_eq!(directory.albums["Guest"].len(), 1);
    assert_eq!(
        api.requests
            .lock()
            .unwrap()
            .iter()
            .filter(|r| *r == "/api/song")
            .count(),
        3
    );
    assert_eq!(navidrome_library::scan_schedule(&config, None)?, 0);
    assert!(navidrome_library::scheduled_refresh(&config)?.is_none());
    assert!(
        !api.requests
            .lock()
            .unwrap()
            .iter()
            .any(|r| r == "startScan")
    );

    // A change of primary credit takes effect on a scheduled import.
    api.songs.lock().unwrap()[2]["albumArtistId"] = json!("Guest");
    assert_eq!(navidrome_library::scan_schedule(&config, Some(1))?, 1);
    let updated =
        LibraryState::from_snapshot(navidrome_library::scheduled_refresh(&config)?.unwrap())?;
    let updated = updated.navidrome_directory.unwrap();
    assert_eq!(updated.owners["Guest"].len(), 1);
    assert!(!updated.owners.contains_key("Other"));
    assert!(navidrome_library::scheduled_refresh(&config)?.is_none());
    assert_eq!(
        api.requests
            .lock()
            .unwrap()
            .iter()
            .filter(|r| *r == "startScan")
            .count(),
        1
    );
    assert_eq!(navidrome_library::scan_schedule(&config, Some(0))?, 0);

    api.songs.lock().unwrap()[2]["libraryId"] = json!(2);
    assert!(media_database::media_snapshot(&config, true).is_err());
    api.songs.lock().unwrap()[2]["libraryId"] = json!(1);
    api.songs.lock().unwrap()[2]["albumArtistId"] = json!("Other");
    assert!(
        media_database::media_snapshot_with_progress(&config, true, &mut |stage| stage
            .current_path
            != "Finishing Navidrome import")
        .is_err()
    );
    drop(api);
    // Bypass the warm directory to exercise SQLite restoration while offline.
    config.library.curated_compilations_path = music.join("Curated").to_string_lossy().into_owned();
    let reopened = LibraryState::from_snapshot(media_database::media_snapshot(&config, false)?)?;
    let reopened = reopened.navidrome_directory.unwrap();
    assert_eq!(updated.ids, reopened.ids);
    assert_eq!(updated.owners, reopened.owners);
    assert_eq!(updated.tracks, reopened.tracks);
    Ok(())
}

#[test]
fn navidrome_import_keeps_primary_and_ordered_guests() -> Result<()> {
    let tmp = tempfile::tempdir()?;
    let store = Storage::new(tmp.path().join("v4_common"))?;
    let music = tmp.path().join("music");
    let mut rows = Vec::new();
    for (folder, id) in [("Album", "record"), ("Compilations", "comp")] {
        fs::create_dir_all(music.join(folder))?;
        let path = format!("{folder}/song.mp3");
        fs::write(music.join(&path), track())?;
        let mut row = song(id, &path, "A", "Owner");
        row["artist"] = json!("A • Guest");
        row["participants"]["artist"] = json!([{"id":"A"},{"id":"Guest"}]);
        row["participants"]["albumartist"] = json!([{"id":"Owner"},{"id":"Guest"}]);
        rows.push(row);
    }
    image::DynamicImage::new_rgb8(64, 64).save(music.join("Album/cover.png"))?;
    let mut cfg = Setup::create(&store, music.clone())?;
    cfg.navidrome = "house:1".into();
    cfg.navidrome_api = true;
    fs::write(store.config_file()?, toml::to_string(&cfg)?)?;
    let api = Server::start(&store, &["A", "Guest", "Owner"], rows)?;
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
    assert_eq!(
        api.requests
            .lock()
            .unwrap()
            .iter()
            .filter(|r| *r == "/api/song")
            .count(),
        2
    );
    assert!(
        !api.requests
            .lock()
            .unwrap()
            .iter()
            .any(|r| r == "startScan")
    );
    api.songs.lock().unwrap()[1]["id"] = json!("record");
    assert!(refresh(&mut db, &cfg).is_err());
    drop(api);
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
    let mut rows = Vec::new();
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
        let mut row = song(id, &path, credit, "Owner");
        row["artist"] = json!("Artist");
        row["title"] = json!(title);
        row["album"] = json!(id);
        row["compilation"] = json!(id != "Album");
        if id != "Album" {
            row["mbzRecordingID"] = json!("");
        }
        if id != "First" {
            row["duration"] = json!(duration);
        }
        rows.push(row);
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
    let _api = Server::start(&store, &["A", "B", "Owner"], rows)?;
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
