use super::LibraryRow;

fn initial(name: &str) -> char {
    name.chars()
        .find(|c| c.is_alphanumeric())
        .map(|c| c.to_ascii_uppercase())
        .filter(char::is_ascii_uppercase)
        .unwrap_or('#')
}

/// Project already filtered library rows. Never rebuild the index or inspect files here.
pub(in super::super) fn project(
    rows: &mut Vec<LibraryRow>,
    view: i32,
    sort: i32,
    letter: &str,
    searching_albums: bool,
) -> usize {
    let mut keep_artist = false;
    let mut count = 0;
    let mut group = 0;
    let mut groups = Vec::new();
    let mut order = Vec::new();
    // The usual A-Z view keeps the model in its natural order with no extra allocations.
    rows.retain(|row| {
        if row.kind == "artist" {
            keep_artist = (view != 2 || row.album_count != 0)
                && letter
                    .chars()
                    .next()
                    .is_none_or(|c| initial(&row.primary) == c);
            if keep_artist {
                group = count;
                count += 1;
                if sort != 0 {
                    groups.push((group, row.album_count));
                }
            }
        } else if !searching_albums && view == 0 {
            return false;
        }
        if keep_artist && sort != 0 {
            order.push(group);
        }
        keep_artist
    });
    if sort != 0 && count > 1 {
        if sort == 1 {
            groups.reverse();
        } else {
            groups.sort_by_key(|&(_, albums)| std::cmp::Reverse(albums));
        }
        let mut positions = vec![0; count];
        for (position, (original, _)) in groups.into_iter().enumerate() {
            positions[original] = position;
        }
        let mut tagged: Vec<_> = order.into_iter().zip(rows.drain(..)).collect();
        tagged.sort_by_key(|(group, _)| positions[*group]);
        rows.extend(tagged.into_iter().map(|(_, row)| row));
    }
    count
}

#[cfg(test)]
mod tests {
    use super::*;
    fn row(name: &str, kind: &str, count: usize) -> LibraryRow {
        LibraryRow {
            primary: name.into(),
            kind: kind.into(),
            album_count: count,
            key: name.into(),
            secondary: String::new(),
            status: String::new(),
            artwork_path: String::new(),
            depth: 0,
            expanded: true,
            selected: false,
            eligible: true,
        }
    }

    #[test]
    fn filtered_groups_keep_their_children_and_album_search() {
        let rows = vec![
            row("1910", "artist", 0),
            row("*Alpha", "artist", 1),
            row("Release", "album-child", 0),
            row("Bravo", "artist", 3),
        ];
        let mut projected = rows.clone();
        assert_eq!(project(&mut projected, 2, 2, "", false), 2);
        assert_eq!(
            projected
                .iter()
                .map(|r| r.primary.as_str())
                .collect::<Vec<_>>(),
            ["Bravo", "*Alpha", "Release"]
        );
        let mut letters = rows.clone();
        assert_eq!(project(&mut letters, 0, 0, "A", true), 1);
        assert_eq!(letters.len(), 2);
        let mut numbers = rows;
        assert_eq!(project(&mut numbers, 0, 0, "#", false), 1);
        assert_eq!(numbers[0].primary, "1910");
    }
}
