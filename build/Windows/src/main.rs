#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use slint::{ComponentHandle, SharedString, VecModel};
use splined_windows::{
    library::{self, Choice, Review, Setup},
    storage::{self, Storage},
};
use std::{cell::RefCell, path::PathBuf, rc::Rc};

slint::slint! {
    import { Button, VerticalBox, HorizontalBox, ListView } from "std-widgets.slint";
    export component App inherits Window {
        title: "SPLINED · Windows";
        preferred-width: 980px; preferred-height: 660px; min-width: 700px; min-height: 480px;
        background: #13181b;
        in property <string> location;
        in property <string> status;
        in property <[string]> rows;
        in property <image> picture;
        in property <string> selection;
        in property <bool> ready;
        in property <bool> busy;
        in property <bool> can-write;
        callback setup();
        callback refresh();
        callback select-row(int);
        callback embed();
        VerticalBox {
            padding: 20px; spacing: 12px;
            HorizontalBox {
                Text {text:"S:P:L:I:N:E:D"; color:#92e4bf; font-size:24px; font-weight:700;}
                Button {text: root.ready ? "Refresh library" : "Choose music folder"; enabled: !root.busy;
                    clicked => {if root.ready {root.refresh();}else{root.setup();}} }
            }
            Text {text: root.location; color:#a8bac0; overflow:elide;}
            HorizontalBox {
                spacing: 16px;
                VerticalBox {
                    Text {text:"Tracks and local matches"; color:#edf2ee; font-size:18px;}
                    ListView {
                        for row[idx] in root.rows: Rectangle {
                            height: 58px; background: touch.has-hover ? #294039 : #1f282c;
                            Text {x:10px; width:parent.width - 20px; text:row; color:#edf2ee; overflow:elide;}
                            touch := TouchArea { enabled:!root.busy;clicked => {root.select-row(idx);} }
                        }
                    }
                }
                VerticalBox {
                    width: 320px;
                    Text {text:"Front artwork"; color:#edf2ee; font-size:18px;}
                    Image {source: root.picture; image-fit:contain; height:300px;}
                    Text {text: root.selection; color:#c4d1d7; wrap:word-wrap; vertical-alignment:top;}
                    Button {text:"Embed selected picture"; enabled:root.can-write && !root.busy;
                        clicked => {root.embed();}}
                }
            }
            Text {text: root.status; color: #a3db9a; wrap:word-wrap;}
        }
    }
}

fn present(app: &App, choices: &Rc<RefCell<Vec<Choice>>>, rows: Vec<Choice>) {
    let labels: Vec<SharedString> = rows
        .iter()
        .map(|c| {
            format!(
                "{}{}\n{}",
                if c.comp { "COMP  " } else { "" },
                c.caption,
                if c.cover.is_empty() {
                    "Review needed"
                } else if !c.picture_digest.is_empty() {
                    "Verified COMP picture"
                } else {
                    &c.album
                }
            )
            .into()
        })
        .collect();
    app.set_rows(Rc::new(VecModel::from(labels)).into());
    *choices.borrow_mut() = rows;
}

fn preview(review: &Review) -> library::Result<slint::Image> {
    let rgb = image::load_from_memory(&review.image)?
        .thumbnail(320, 320)
        .to_rgb8();
    Ok(slint::Image::from_rgb8(
        slint::SharedPixelBuffer::clone_from_slice(rgb.as_raw(), rgb.width(), rgb.height()),
    ))
}

fn run() -> library::Result<()> {
    let app = App::new()?;
    let root = if let Some(path) = std::env::var_os(storage::ROOT_ENV) {
        PathBuf::from(path)
    } else {
        PathBuf::from(std::env::var_os("LOCALAPPDATA").ok_or("Set SPLINED_STORAGE_ROOT")?)
            .join("SPLINED/v4_common")
    };
    let store = Storage::new(root)?;
    let choices = Rc::new(RefCell::new(Vec::<Choice>::new()));
    let selection = Rc::new(RefCell::new(None::<Review>));
    app.set_location(store.root().display().to_string().into());
    app.set_status("Choose the music folder to create an independent Windows library.".into());
    app.set_selection("Select a track to preview a local cover.".into());
    if store.config_file()?.exists() {
        let cfg = Setup::load(&store)?;
        let db = library::open(&store, &cfg)?;
        app.set_location(cfg.music.display().to_string().into());
        app.set_ready(true);
        present(&app, &choices, library::choices(&db)?);
        app.set_status("Local library opened. Refresh to pick up file changes.".into());
    }
    app.on_setup({
        let weak = app.as_weak();
        let store = store.clone();
        move || {
            let app = weak.unwrap();
            if let Some(folder) = rfd::FileDialog::new().pick_folder() {
                match Setup::create(&store, folder) {
                    Ok(cfg) => {
                        app.set_location(cfg.music.display().to_string().into());
                        app.set_ready(true);
                        app.invoke_refresh();
                    }
                    Err(e) => app.set_status(e.to_string().into()),
                }
            }
        }
    });
    app.on_refresh({
        let timer = Rc::new(slint::Timer::default());
        let weak = app.as_weak();
        let store = store.clone();
        let choices = choices.clone();
        let review = selection.clone();
        move || {
            let app = weak.unwrap();
            app.set_busy(true);
            app.set_can_write(false);
            review.borrow_mut().take();
            app.set_picture(Default::default());
            app.set_selection("Select a track to preview a local cover.".into());
            app.set_status("Reading local music and artwork…".into());
            let storage = store.clone();
            let done = weak.clone();

            let choices = choices.clone();
            let (tx, rx) = std::sync::mpsc::channel();
            std::thread::spawn(move || {
                let work = || -> library::Result<_> {
                    let cfg = Setup::load(&storage)?;
                    let mut db = library::open(&storage, &cfg)?;
                    let count = library::refresh(&mut db, &cfg)?;
                    Ok((count, library::choices(&db)?))
                };
                let _ = tx.send(work().map_err(|e| e.to_string()));
            });
            let keep = Rc::downgrade(&timer);
            timer.start(
                slint::TimerMode::Repeated,
                std::time::Duration::from_millis(100),
                move || {
                    let Some(app) = done.upgrade() else {
                        if let Some(t) = keep.upgrade() {
                            t.stop();
                        }
                        return;
                    };
                    match rx.try_recv() {
                        Ok(Ok((count, rows))) => {
                            present(&app, &choices, rows);
                            app.set_status(
                                format!("{count} tracks · local library refreshed").into(),
                            );
                        }
                        Ok(Err(e)) => app.set_status(e.into()),
                        Err(std::sync::mpsc::TryRecvError::Empty) => {
                            return;
                        }
                        Err(_) => app.set_status("Library refresh interrupted".into()),
                    }
                    app.set_busy(false);
                    if let Some(t) = keep.upgrade() {
                        t.stop();
                    }
                },
            );
        }
    });
    app.on_select_row({
        let weak = app.as_weak();
        let review = selection.clone();
        let store = store.clone();
        move |i| {
            let app = weak.unwrap();
            app.set_picture(Default::default());
            app.set_can_write(false);
            review.borrow_mut().take();
            let Some(c) = choices.borrow().get(i as usize).cloned() else {
                return;
            };
            if c.cover.is_empty() {
                app.set_selection(c.target.into());
                app.set_status(
                    "No verified local cover. Check the recording and artist credits.".into(),
                );
                return;
            }
            app.set_selection(format!("{}\n{}", c.target, c.cover).into());
            let work = || -> library::Result<_> {
                let item = Review::prepare(&Setup::load(&store)?, c)?;
                app.set_picture(preview(&item)?);
                app.set_can_write(true);
                app.set_status(
                    "Review this picture before embedding it in the selected track.".into(),
                );
                *review.borrow_mut() = Some(item);
                Ok(())
            };
            if let Err(e) = work() {
                app.set_status(e.to_string().into());
            }
        }
    });
    app.on_embed({
        let weak = app.as_weak();
        move || {
            let app = weak.unwrap();
            let Some(item) = selection.borrow_mut().take() else {
                return;
            };
            app.set_can_write(false);
            let save = || -> library::Result<()> {
                let cfg = Setup::load(&store)?;
                item.save(&library::open(&store, &cfg)?, &cfg)
            };
            match save() {
                Ok(()) => app.set_status("Front picture verified.".into()),
                Err(e) => app.set_status(e.to_string().into()),
            }
        }
    });
    app.run()?;
    Ok(())
}

fn main() {
    if let Err(e) = run() {
        rfd::MessageDialog::new()
            .set_title("SPLINED setup")
            .set_description(e.to_string())
            .show();
    }
}
