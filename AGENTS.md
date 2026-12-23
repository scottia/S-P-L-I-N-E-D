# Working on SPLINED v4

Start with [the client foundation](docs/splined-v4-design.md). Keep Windows and WebGUI usable independently. Reuse working artwork code selectively and keep the branch free of inherited application history.

- Give each installation a fresh `v4_common` root. Windows owns SQLite. WebGUI owns PostgreSQL. Never open or import a previous SPLINED store.
- Use Navidrome's library relationships when selected. Keep standalone folders available. A missing MusicBrainz release ID does not erase a compilation's identity.
- Change artwork only. Preserve audio, metadata, tag versions and other pictures. Require an explicit selection, verify before replacement and read the result back.
- Exercise the same cases in both clients using disposable databases and generated media. Keep user libraries, credentials and build output out of the repository.
