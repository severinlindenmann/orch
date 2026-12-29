//! Keeps made-up text out of a transcript (ORCH-3485). Whisper writes text on silence and noise: subtitle
//! credits from its training data ("Untertitelung des ZDF, 2020"), the same sentence again and again, music
//! marks. The engine sends only the speech parts (voice detection) to the model; what still comes back is
//! checked here. Pure code: no model needed to test it.
use crate::engine::Segment;

/// Samples per second (16 kHz mono, as the engine gets them).
const RATE: usize = 16_000;

/// A piece whose loudest sample stays below this is digital silence (a muted track): about -60 dBFS.
/// Peak, not average, so one short quiet word in a long silence still counts.
pub const SILENT_PEAK: f32 = 0.001;

/// Two speech parts closer than this are decoded together, with the real audio in between.
pub const MAX_GAP: usize = 2 * RATE;
/// A chunk of joined speech parts stays at most this long (Whisper's window is 30 s).
pub const MAX_SPAN: usize = 28 * RATE;
/// A shorter chunk is widened with the real audio around it: Whisper does badly on tiny clips.
pub const MIN_SPAN: usize = RATE;

/// The reference rule (OpenAI's Whisper, faster-whisper): a segment the model says is probably not speech
/// AND whose words it was unsure of is dropped. A sure segment stays even when "no speech" is high.
pub const NO_SPEECH_MAX: f32 = 0.6;
pub const LOGPROB_MIN: f32 = -1.0;

/// A phrase repeated this many times in a row inside one segment is a loop: cut to one.
const LOOP_MIN: usize = 5;
/// The longest phrase (in words) checked for loops.
const LOOP_WORDS: usize = 8;
/// The same segment text this many times in a row: keep the first only.
const SAME_MIN: usize = 3;

pub fn digital_silence(samples: &[f32]) -> bool {
    samples.iter().all(|v| v.abs() < SILENT_PEAK)
}

/// Group speech parts (sample ranges, in order) into chunks to decode one by one. A chunk is real audio from
/// its first part's start to its last part's end, so Whisper's times only need the chunk's start added; no
/// segment crosses a cut. Long silences between chunks are never decoded.
pub fn chunks(parts: &[(usize, usize)], len: usize) -> Vec<(usize, usize)> {
    let mut out: Vec<(usize, usize)> = vec![];
    for &(a, b) in parts {
        let (a, b) = (a.min(len), b.min(len));
        if b <= a {
            continue;
        }
        match out.last_mut() {
            Some(last) if a <= last.1 + MAX_GAP && b.max(last.1) - last.0 <= MAX_SPAN => {
                last.1 = last.1.max(b);
            }
            _ => out.push((a, b)),
        }
    }
    for c in out.iter_mut() {
        if c.1 - c.0 < MIN_SPAN {
            let more = MIN_SPAN - (c.1 - c.0);
            let a = c.0.saturating_sub(more / 2);
            let b = (a + MIN_SPAN).min(len);
            *c = (b.saturating_sub(MIN_SPAN), b);
        }
    }
    out
}

/// The reference rule, see [`NO_SPEECH_MAX`].
pub fn unsure_silence(no_speech: f32, avg_logprob: f32) -> bool {
    no_speech > NO_SPEECH_MAX && avg_logprob < LOGPROB_MIN
}

/// Lower case, letters and digits only, single spaces: how two texts are compared.
fn plain(s: &str) -> String {
    s.chars()
        .map(|c| {
            if c.is_alphanumeric() {
                c.to_lowercase().next().unwrap_or(c)
            } else {
                ' '
            }
        })
        .collect::<String>()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

/// Subtitle credits and slogans Whisper learnt from TV subtitles; nobody says them in a meeting.
/// A short segment (at most [`CREDIT_WORDS`] words) that contains all words of one entry is dropped. Only for
/// words nobody uses together in a real sentence; the rest is matched by its wording below.
const CREDIT_WORDS: usize = 12;
const ALWAYS: &[&[&str]] = &[
    &["untertitel", "zdf"],
    &["untertitelung", "zdf"],
    &["untertitel", "funk"],
    &["untertitel", "amara"],
    &["untertitelung", "amara"],
    &["untertitel", "ard"],
    &["untertitel", "ndr"],
    &["untertitel", "wdr"],
    &["untertitel", "swr"],
    &["untertitel", "br"],
    &["sendung", "untertitelt"],
    &["amara", "org"],
    &["vertraue", "und", "glaube", "göttliche", "kraft"],
];

/// Credits whose words people also use in real sentences ("im Auftrag des ZDF", "the subtitles by Friday"):
/// known by their wording, not by loose words (ORCH-5494). Still only in a short segment.
/// ORCH-3971: the credit worded without "Untertitel" ("ARD Text im Auftrag von Funk"). The segment starts so.
const CREDIT_STARTS: &[&str] = &["ard text im auftrag", "zdf text im auftrag"];
/// The whole segment is this, with or without a year after it ("Im Auftrag des ZDF, 2020").
const CREDIT_WHOLE: &[&str] = &[
    "im auftrag von funk",
    "im auftrag des zdf",
    "im auftrag des zdf für funk",
];
/// "Subtitles by <name>": the segment starts so and names a known subtitle maker.
const CREDIT_BY: &[&str] = &["subtitles by", "subtitled by"];
const CREDIT_NAMES: &[&str] = &["amara"];

/// Phrases Whisper says on silence that a person could also say: dropped only when the whole segment is the
/// phrase AND it is the only thing the model heard in its chunk.
const ALONE: &[&str] = &[
    "vielen dank fürs zuschauen",
    "danke fürs zuschauen",
    "thank you for watching",
    "thanks for watching",
    "please subscribe",
    "untertitel",
    "musik",
    "applaus",
];

/// What follows `phrase` at the start of `p`, cut at a word: "" when `p` is the phrase, None when it starts
/// differently ("subtitles byte" does not start with "subtitles by").
fn after<'a>(p: &'a str, phrase: &str) -> Option<&'a str> {
    let rest = p.strip_prefix(phrase)?;
    (rest.is_empty() || rest.starts_with(' ')).then(|| rest.trim_start())
}

fn year(s: &str) -> bool {
    s.len() == 4 && s.chars().all(|c| c.is_ascii_digit())
}

fn always_wrong(p: &str) -> bool {
    let words: Vec<&str> = p.split(' ').collect();
    if words.len() > CREDIT_WORDS {
        return false;
    }
    ALWAYS
        .iter()
        .any(|need| need.iter().all(|w| words.contains(w)))
        || CREDIT_STARTS.iter().any(|c| after(p, c).is_some())
        || CREDIT_WHOLE
            .iter()
            .any(|c| after(p, c).is_some_and(|rest| rest.is_empty() || year(rest)))
        || (CREDIT_BY.iter().any(|c| after(p, c).is_some())
            && CREDIT_NAMES.iter().any(|n| words.contains(n)))
}

/// A note in brackets or stars only ("[Musik]", "*Applaus*", "(lacht)") or no letters at all ("♪", "...").
fn only_marks(s: &str) -> bool {
    let t = s.trim();
    if !t.chars().any(|c| c.is_alphanumeric()) {
        return true;
    }
    let pairs = [('[', ']'), ('(', ')'), ('*', '*'), ('♪', '♪')];
    pairs.iter().any(|(a, b)| {
        t.strip_prefix(*a)
            .and_then(|r| r.strip_suffix(*b))
            .is_some_and(|inner| !inner.contains(*b))
    })
}

/// Cut a phrase of 1 to 8 words repeated 5 or more times in a row down to once.
pub fn cut_loops(s: &str) -> String {
    let words: Vec<&str> = s.split_whitespace().collect();
    let keys: Vec<String> = words.iter().map(|w| plain(w)).collect();
    let mut out: Vec<&str> = vec![];
    let mut i = 0;
    'outer: while i < words.len() {
        for n in 1..=LOOP_WORDS {
            if i + n * LOOP_MIN > words.len() {
                break;
            }
            let mut reps = 1;
            while i + (reps + 1) * n <= words.len()
                && keys[i + reps * n..i + (reps + 1) * n] == keys[i..i + n]
            {
                reps += 1;
            }
            if reps >= LOOP_MIN && keys[i..i + n].iter().any(|k| !k.is_empty()) {
                out.extend_from_slice(&words[i..i + n]);
                i += reps * n;
                continue 'outer;
            }
        }
        out.push(words[i]);
        i += 1;
    }
    out.join(" ")
}

/// The segments of one decoded chunk, cleaned: marks, credits and loops out; a lone silence phrase out.
pub fn clean_chunk(segments: Vec<Segment>) -> Vec<Segment> {
    let mut kept: Vec<Segment> = segments
        .into_iter()
        .filter_map(|mut s| {
            if only_marks(&s.text) || always_wrong(&plain(&s.text)) {
                return None;
            }
            s.text = cut_loops(&s.text);
            Some(s)
        })
        .collect();
    if kept.len() == 1 && ALONE.contains(&plain(&kept[0].text).as_str()) {
        kept.clear();
    }
    kept
}

/// The same text of 3 or more words, 3 or more times in a row (across chunks too): keep the first. Short
/// answers ("Ja.") said again and again are real.
pub fn drop_repeats(segments: Vec<Segment>) -> Vec<Segment> {
    let keys: Vec<String> = segments.iter().map(|s| plain(&s.text)).collect();
    let mut out = vec![];
    let mut i = 0;
    while i < segments.len() {
        let mut j = i + 1;
        while j < segments.len() && keys[j] == keys[i] {
            j += 1;
        }
        let long = keys[i].split(' ').filter(|w| !w.is_empty()).count() >= 3;
        let run = if long && j - i >= SAME_MIN { 1 } else { j - i };
        out.extend_from_slice(&segments[i..i + run]);
        i = j;
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn seg(t: &str) -> Segment {
        Segment {
            start: 0.0,
            end: 1.0,
            text: t.into(),
        }
    }
    fn texts(v: &[Segment]) -> Vec<&str> {
        v.iter().map(|s| s.text.as_str()).collect()
    }

    #[test]
    fn digital_silence_is_found_by_its_peak() {
        assert!(digital_silence(&[0.0; 16_000]));
        assert!(digital_silence(&[0.0005; 16_000]));
        let mut one_word = vec![0.0; 160_000];
        one_word[80_000] = 0.05;
        assert!(!digital_silence(&one_word));
    }

    #[test]
    fn near_parts_join_far_parts_stay_apart() {
        let s = RATE;
        // 1-3 s and 4-6 s join (gap 1 s); 20-21 s stays apart (gap 14 s)
        let c = chunks(&[(s, 3 * s), (4 * s, 6 * s), (20 * s, 21 * s)], 30 * s);
        assert_eq!(c, vec![(s, 6 * s), (20 * s, 21 * s)]);
    }

    #[test]
    fn a_chunk_never_grows_past_its_span() {
        let s = RATE;
        let parts: Vec<_> = (0..20).map(|i| (i * 2 * s, i * 2 * s + s)).collect();
        let c = chunks(&parts, 60 * s);
        assert!(c.len() >= 2);
        assert!(c.iter().all(|(a, b)| b - a <= MAX_SPAN));
        // nothing lost: every part sits inside a chunk
        for (a, b) in parts {
            assert!(c.iter().any(|(x, y)| *x <= a && b <= *y));
        }
    }

    #[test]
    fn a_tiny_part_is_widened_with_real_audio() {
        let s = RATE;
        // a 0.4 s "Nein" at 5 s: one second around it
        let c = chunks(&[(5 * s, 5 * s + 6_400)], 10 * s);
        assert_eq!(c[0].1 - c[0].0, MIN_SPAN);
        assert!(c[0].0 <= 5 * s && 5 * s + 6_400 <= c[0].1);
        // at the very start and end, and a piece shorter than a second
        assert_eq!(chunks(&[(0, 3_000)], 10 * s), vec![(0, s)]);
        assert_eq!(
            chunks(&[(10 * s - 3_000, 10 * s)], 10 * s),
            vec![(9 * s, 10 * s)]
        );
        assert_eq!(chunks(&[(100, 3_000)], 8_000), vec![(0, 8_000)]);
    }

    #[test]
    fn one_long_part_is_one_chunk_and_parts_past_the_end_are_cut() {
        let s = RATE;
        assert_eq!(chunks(&[(0, 50 * s)], 50 * s), vec![(0, 50 * s)]);
        assert_eq!(chunks(&[(9 * s, 12 * s)], 10 * s), vec![(9 * s, 10 * s)]);
        assert!(chunks(&[(12 * s, 13 * s)], 10 * s).is_empty());
    }

    #[test]
    fn the_reference_rule_needs_both_parts() {
        assert!(unsure_silence(0.8, -1.4));
        assert!(!unsure_silence(0.8, -0.3), "sure words stay");
        assert!(!unsure_silence(0.2, -1.4), "speech stays");
    }

    #[test]
    fn the_owners_example_is_cleaned() {
        // ORCH-3485: a real Teams call, every 30 s piece of silence gave these
        for t in [
            "Untertitelung des ZDF, 2020",
            "Die Sendung wurde vom NDR live untertitelt.",
            "Vertraue und glaube, es hilft, es heilt die göttliche Kraft!",
            "Untertitel im Auftrag des ZDF für funk, 2017",
            "Untertitel der Amara.org-Community",
            // ORCH-3971: a real Teams call of 11 Dec, first line of the call
            "ARD Text im Auftrag von Funk",
            "ZDF Text im Auftrag von funk, 2017",
            "Untertitelung im Auftrag des ZDF, 2021",
            "Subtitles by the Amara.org community",
            "[Musik]",
            "*Applaus*",
            "♪",
            "♪ la la la ♪",
            "...",
        ] {
            assert!(clean_chunk(vec![seg(t)]).is_empty(), "{t}");
        }
    }

    #[test]
    fn real_speech_stays() {
        for t in [
            "Ich schicke dir die Untertitel morgen.",
            "Danke, das hilft.",
            "Ja, genau.",
            "Thank you, Anna, for the numbers.",
            "Wir glauben, dass das funktioniert.",
            "Wir arbeiten im Auftrag des Kunden.",
            "Funk ist ein Kanal von ARD und ZDF.",
            "Schau mal im ARD Text nach.",
            "Can you check the subtitles, I wrote them by hand last week for the new video?",
            "♪ Happy birthday",
        ] {
            assert_eq!(texts(&clean_chunk(vec![seg(t)])), vec![t], "{t}");
        }
    }

    #[test]
    fn a_real_sentence_with_the_words_of_a_credit_stays() {
        // ORCH-5494: a credit is known by its wording, not by loose words anywhere in the segment
        for t in [
            "Wir bauen das Funk-Modul im Auftrag des Kunden.",
            "Die Studie machen wir im Auftrag des ZDF.",
            "Im ARD Text steht der Auftrag schon drin.",
            "Please send me the subtitles by Friday.",
            "The subtitles by Anna are ready.",
            "Subtitles by Friday would be great.",
        ] {
            assert_eq!(texts(&clean_chunk(vec![seg(t)])), vec![t], "{t}");
        }
        // the credits themselves still go, with or without a year
        for t in [
            "ARD Text im Auftrag von Funk",
            "ZDF Text im Auftrag von funk, 2017",
            "Im Auftrag von Funk",
            "Im Auftrag des ZDF, 2020",
            "Im Auftrag des ZDF für funk, 2017",
            "Subtitles by the Amara.org community",
            "Subtitled by the Amara community",
        ] {
            assert!(clean_chunk(vec![seg(t)]).is_empty(), "{t}");
        }
    }

    #[test]
    fn a_lone_silence_phrase_goes_but_not_inside_a_talk() {
        assert!(clean_chunk(vec![seg("Vielen Dank fürs Zuschauen!")]).is_empty());
        assert!(clean_chunk(vec![seg("Thanks for watching!")]).is_empty());
        let talk = clean_chunk(vec![
            seg("Das war alles von mir."),
            seg("Danke fürs Zuschauen."),
        ]);
        assert_eq!(
            texts(&talk),
            vec!["Das war alles von mir.", "Danke fürs Zuschauen."]
        );
        // short words people really say alone stay
        for t in ["Thank you.", "Tschüss!", "Ja."] {
            assert_eq!(texts(&clean_chunk(vec![seg(t)])), vec![t]);
        }
    }

    #[test]
    fn loops_are_cut_to_once() {
        assert_eq!(cut_loops("Ja. Ja. Ja. Ja. Ja. Ja. Ja."), "Ja.");
        assert_eq!(
            cut_loops("Wir machen das so. Ich gehe nach Hause. Ich gehe nach Hause. Ich gehe nach Hause. Ich gehe nach Hause. Ich gehe nach Hause."),
            "Wir machen das so. Ich gehe nach Hause."
        );
        // a few repeats are normal speech
        assert_eq!(cut_loops("Ja, ja, ja, genau."), "Ja, ja, ja, genau.");
        assert_eq!(cut_loops(""), "");
    }

    #[test]
    fn the_same_segment_three_times_keeps_the_first() {
        let v = drop_repeats(vec![
            seg("Hallo."),
            seg("Alle ignorieren dich."),
            seg("Alle ignorieren dich."),
            seg("Alle ignorieren dich."),
            seg("Ja."),
            seg("Ja."),
            seg("Ja."),
        ]);
        assert_eq!(
            texts(&v),
            vec!["Hallo.", "Alle ignorieren dich.", "Ja.", "Ja.", "Ja."]
        );
    }
}
