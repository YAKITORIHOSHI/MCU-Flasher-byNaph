//! Web addresses and IP addresses in Serial monitor rows: found, underlined and opened in
//! the computer's default browser on a click. Only http and https addresses are opened;
//! a bare IPv4 address (with an optional port and path) or a `name.local` host opens as http.

use eframe::egui::{
    Color32, Stroke,
    text::{LayoutJob, LayoutSection},
};
use std::ops::Range;

#[derive(Clone, Debug, PartialEq)]
pub struct Link {
    /// Byte range of the address in the row's shown text.
    pub range: Range<usize>,
    /// What the browser opens.
    pub url: String,
}

/// Characters an address can hold; anything else ends it.
fn address_char(c: char) -> bool {
    c.is_ascii_alphanumeric() || "-._~:/?#[]@!$&'()*+,;=%".contains(c)
}

/// Punctuation that ends a sentence rather than an address.
fn trim_end(text: &str) -> &str {
    let mut end = text.len();
    while end > 0 {
        let c = text[..end].chars().next_back().unwrap_or(' ');
        let unbalanced = match c {
            ')' => text[..end].matches('(').count() < text[..end].matches(')').count(),
            ']' => text[..end].matches('[').count() < text[..end].matches(']').count(),
            '.' | ',' | ';' | ':' | '!' | '?' | '\'' | '"' => true,
            _ => false,
        };
        if !unbalanced {
            break;
        }
        end -= c.len_utf8();
    }
    &text[..end]
}

/// `a.b.c.d` with each part 0 to 255 and no leading zeros beyond one digit.
fn ipv4(text: &str) -> bool {
    let parts: Vec<&str> = text.split('.').collect();
    parts.len() == 4
        && parts.iter().all(|part| {
            !part.is_empty()
                && part.len() <= 3
                && part.bytes().all(|b| b.is_ascii_digit())
                && (part.len() == 1 || !part.starts_with('0'))
                && part.parse::<u16>().is_ok_and(|value| value <= 255)
        })
}

/// A bare host this line may name: an IPv4 address or an mDNS `name.local`, each with an
/// optional `:port` and `/path`.
fn bare_host(token: &str) -> bool {
    let host_end = token.find([':', '/']).unwrap_or(token.len());
    let (host, rest) = token.split_at(host_end);
    let host_ok = ipv4(host)
        || host.len() > 6
            && host.to_ascii_lowercase().ends_with(".local")
            && host[..host.len() - 6]
                .split('.')
                .all(|label| label.len() > 1)
            && host[..host.len() - 6].split('.').all(|label| {
                !label.is_empty()
                    && label
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b == b'-')
            });
    if !host_ok {
        return false;
    }
    let (port, _path) = match rest.strip_prefix(':') {
        Some(after) => {
            let end = after.find('/').unwrap_or(after.len());
            (Some(&after[..end]), &after[end..])
        }
        None => (None, rest),
    };
    port.is_none_or(|port| {
        !port.is_empty()
            && port.len() <= 5
            && port.bytes().all(|b| b.is_ascii_digit())
            && port
                .parse::<u32>()
                .is_ok_and(|value| (1..=65535).contains(&value))
    })
}

/// Every address in one row of text, in order.
pub fn find(text: &str) -> Vec<Link> {
    let mut links = Vec::new();
    let mut start = 0;
    while start < text.len() {
        let rest = &text[start..];
        let Some(offset) = rest.find(|c: char| address_char(c)) else {
            break;
        };
        let begin = start + offset;
        let length = text[begin..]
            .find(|c: char| !address_char(c))
            .unwrap_or(text.len() - begin);
        let raw = &text[begin..begin + length];
        // A token may carry a prefix such as `ip:` or `(`: look for the address inside it.
        let found = ["https://", "http://"]
            .iter()
            .filter_map(|scheme| raw.to_ascii_lowercase().find(scheme))
            .min()
            .map(|at| (at, true))
            .or_else(|| {
                raw.char_indices()
                    .filter(|(at, c)| {
                        (*at == 0
                            || !raw[..*at]
                                .ends_with(|p: char| p.is_ascii_alphanumeric() || p == '.'))
                            && c.is_ascii_alphanumeric()
                    })
                    .map(|(at, _)| at)
                    .find(|at| bare_host(trim_end(&raw[*at..])))
                    .map(|at| (at, false))
            });
        if let Some((at, schemed)) = found {
            let address = trim_end(&raw[at..]);
            let url = if schemed {
                address.to_owned()
            } else {
                format!("http://{address}")
            };
            if !schemed || address.len() > address.find("://").map_or(0, |at| at + 3) {
                links.push(Link {
                    range: begin + at..begin + at + address.len(),
                    url,
                });
            }
        }
        start = begin + length.max(1);
    }
    links
}

/// The link under a byte offset of the row's text, if any.
pub fn at(links: &[Link], byte: usize) -> Option<&Link> {
    links.iter().find(|link| link.range.contains(&byte))
}

/// Underline each link in a laid-out row and give it the link color.
pub fn style(job: &mut LayoutJob, links: &[Link], color: Color32) {
    if links.is_empty() {
        return;
    }
    let mut sections = Vec::with_capacity(job.sections.len() + links.len() * 2);
    for section in &job.sections {
        let mut cuts = vec![section.byte_range.start, section.byte_range.end];
        for link in links {
            for edge in [link.range.start, link.range.end] {
                if section.byte_range.contains(&edge) {
                    cuts.push(edge);
                }
            }
        }
        cuts.sort_unstable();
        cuts.dedup();
        for pair in cuts.windows(2) {
            let range = pair[0]..pair[1];
            let mut format = section.format.clone();
            if at(links, range.start).is_some() {
                format.color = color;
                format.underline = Stroke::new(1.0_f32, color);
            }
            sections.push(LayoutSection {
                leading_space: if range.start == section.byte_range.start {
                    section.leading_space
                } else {
                    0.0
                },
                byte_range: range,
                format,
            });
        }
    }
    job.sections = sections;
}

#[cfg(test)]
mod tests {
    use super::*;

    fn urls(text: &str) -> Vec<String> {
        find(text).into_iter().map(|link| link.url).collect()
    }

    #[test]
    fn addresses_in_device_output_become_links() {
        assert_eq!(
            urls("Open http://192.168.4.1/ in a browser."),
            ["http://192.168.4.1/"]
        );
        assert_eq!(
            urls("WiFi connected, IP address: 192.168.1.42"),
            ["http://192.168.1.42"]
        );
        assert_eq!(
            urls("I (5123) esp_netif: got ip:10.0.0.7, mask: 255.255.255.0"),
            ["http://10.0.0.7", "http://255.255.255.0"]
        );
        assert_eq!(
            urls("Web server at 192.168.1.42:8080/status"),
            ["http://192.168.1.42:8080/status"]
        );
        assert_eq!(
            urls("See (https://example.com/docs?a=1)."),
            ["https://example.com/docs?a=1"]
        );
        assert_eq!(
            urls("mDNS: http://rover.local and rover.local:80"),
            ["http://rover.local", "http://rover.local:80"]
        );
        assert_eq!(
            urls("[https://example.com/a_(b)]"),
            ["https://example.com/a_(b)"]
        );
    }

    #[test]
    fn numbers_and_versions_stay_plain_text() {
        for text in [
            "v1.2.3",
            "1.2.3.4.5",
            "999.1.1.1",
            "temp=23.5",
            "01.2.3.4",
            "heap 123456",
            "http://",
            "10.0.0.7:99999",
            "file.ino",
            "ftp://host/x",
            "x.local",
        ] {
            assert!(urls(text).is_empty(), "{text}: {:?}", urls(text));
        }
    }

    #[test]
    fn a_click_finds_its_link_and_styling_keeps_every_byte() {
        let text = "IP 192.168.1.42 ready";
        let links = find(text);
        assert_eq!(
            at(&links, 3).map(|link| link.url.as_str()),
            Some("http://192.168.1.42")
        );
        assert!(at(&links, 2).is_none() && at(&links, 15).is_none());
        let mut job = LayoutJob::simple_singleline(text.into(), Default::default(), Color32::WHITE);
        style(&mut job, &links, Color32::BLUE);
        assert_eq!(job.sections.len(), 3);
        assert_eq!(job.sections.last().unwrap().byte_range.end, text.len());
        assert_eq!(job.sections[1].format.underline.color, Color32::BLUE);
    }
}
