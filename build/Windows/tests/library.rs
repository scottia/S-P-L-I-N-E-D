use splined_core::{embedded_artwork, library::*, review_storage::Storage};
use std::fs;

#[test]
fn isolated_setup_and_restart() -> Result<()> {
    let tmp = tempfile::tempdir()?;
    let root = tmp.path();
    let music = root.join("music");
    fs::create_dir(&music)?;
    assert!(Storage::new(root.join("v4_common/v4_common")).is_err());
    let store = Storage::new(root.join("v4_common"))?;
    let mut cfg = Setup::create(&store, music.clone())?;
    assert!(!store.root().join("_db/postgres").exists());
    assert!(store.path("pgdata").is_err());
    assert!(Setup::create(&store, music).is_err());
    drop(open(&store, &cfg)?);
    let restored = Setup::load(&store)?;
    assert!(choices(&open(&store, &restored)?)?.is_empty());
    cfg.installation = "a".repeat(32);
    assert!(open(&store, &cfg).is_err());
    let db_path = store.path("sqlite")?.join("splined-v4.sqlite");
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
    let rows = choices(&db)?;
    assert!(rows[0].comp && rows[0].cover.is_empty());
    assert_eq!(rows[1].cover, "Album/cover.png");
    let input = store.path("config_windows")?.join("navidrome.jsonl");
    let mut rows = String::new();
    for (path, id) in [("Album/a.mp3", "one"), ("Compilations/b.mp3", "two")] {
        rows.push_str(&serde_json::json!({"path":path,"album_id":id,"track_id":id,"artist":"Test","title":"Title","album":"Same title","recording":"aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa","release_id":"","compilation":false,"credits":["one","two"],"participants":{}}).to_string());
        rows.push('\n');
    }
    cfg.navidrome = "test:1".into();
    fs::write(
        &input,
        format!("{rows}{{\"count\":2,\"scope\":\"test:1\"}}\n"),
    )?;
    refresh(&mut db, &cfg)?;
    let choice = choices(&db)?[0].clone();
    assert_eq!(choice.album_key, "nd:test:1:one");
    fs::write(&input, rows)?;
    assert!(refresh(&mut db, &cfg).is_err());
    assert_eq!(choices(&db)?[0].cover, "Album/cover.png");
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
    db.execute("UPDATE tracks SET cover=''", [])?;
    db.execute("INSERT INTO tracks SELECT 'Compilations/c.mp3',album_key,album,artist,title,recording,release_id,1,'','c','{}' FROM tracks WHERE path='Compilations/b.mp3'",[])?;
    db.execute(
        "INSERT INTO credits VALUES ('Compilations/c.mp3',0,'one')",
        [],
    )?;
    let fallback = choices(&db)?
        .into_iter()
        .find(|c| c.target.ends_with("c.mp3"))
        .unwrap();
    assert_eq!(Review::prepare(&cfg, fallback.clone())?.image, review.image);
    fs::write(&target, track())?;
    assert!(Review::prepare(&cfg, fallback).is_err());
    Ok(())
}
