//! Outgoing mail: the sign-in code and the weekly teaser (teaser.rs). MINI_SMTP_URL set: sent over SMTP
//! (lettre, rustls). Unset or "log": nothing leaves the server; sign-in mails go to the server log and teaser
//! mails are written as .eml files to `$DATA_DIR/outbox/` (development). Tests use the in-memory mailer.
use crate::Settings;
use std::sync::Mutex;

#[derive(Clone, Debug, Default)]
pub struct Mail {
    pub to: String,
    pub subject: String,
    /// the plain-text part (every mail has one)
    pub body: String,
    /// the HTML part, when there is one (multipart/alternative)
    pub html: Option<String>,
    /// extra headers, e.g. List-Unsubscribe
    pub headers: Vec<(String, String)>,
}

pub enum Mailer {
    Log,
    Smtp { transport: lettre::SmtpTransport, from: lettre::message::Mailbox },
    Memory(Mutex<Vec<Mail>>),
}

/// The sender written into .eml files in log mode when MINI_MAIL_FROM is not set.
pub const LOG_FROM: &str = "fernscout-mini <mini@localhost>";

/// The whole message (headers + parts) as lettre builds it.
pub fn message(from: &lettre::message::Mailbox, m: &Mail) -> Result<lettre::Message, String> {
    use lettre::message::header::{ContentType, HeaderName, HeaderValue};
    use lettre::message::{MultiPart, SinglePart};
    let mut b = lettre::Message::builder().from(from.clone()).to(m.to.parse().map_err(|e| format!("bad address: {e}"))?).subject(m.subject.clone());
    for (k, v) in &m.headers {
        let name = HeaderName::new_from_ascii(k.clone()).map_err(|_| format!("bad header name {k}"))?;
        b = b.raw_header(HeaderValue::new(name, v.clone()));
    }
    match &m.html {
        None => b.header(ContentType::TEXT_PLAIN).body(m.body.clone()).map_err(|e| e.to_string()),
        Some(h) => b
            .multipart(MultiPart::alternative().singlepart(SinglePart::plain(m.body.clone())).singlepart(SinglePart::html(h.clone())))
            .map_err(|e| e.to_string()),
    }
}

impl Mailer {
    pub fn from_settings(s: &Settings) -> Result<Mailer, String> {
        match s.smtp_url.as_deref() {
            None | Some("log") => Ok(Mailer::Log),
            Some(url) => {
                // the mailed link must never be built from the request's Host header (link poisoning)
                if s.public_url.as_deref().map(|u| !(u.starts_with("https://") || u.starts_with("http://"))).unwrap_or(true) {
                    return Err("MINI_PUBLIC_URL (http:// or https://) is required when MINI_SMTP_URL is set".into());
                }
                // smtps://user:pass@host:465  or  smtp://user:pass@host:587?tls=required
                let transport = lettre::SmtpTransport::from_url(url).map_err(|e| format!("MINI_SMTP_URL: {e}"))?.timeout(Some(std::time::Duration::from_secs(20))).build();
                let from = s.mail_from.as_deref().ok_or("MINI_MAIL_FROM is required when MINI_SMTP_URL is set")?;
                let from = from.parse().map_err(|e| format!("MINI_MAIL_FROM: {e}"))?;
                Ok(Mailer::Smtp { transport, from })
            }
        }
    }

    pub fn is_log(&self) -> bool {
        matches!(self, Mailer::Log)
    }

    /// Blocking send (call from spawn_blocking).
    pub fn send(&self, m: Mail) -> Result<(), String> {
        match self {
            Mailer::Log => {
                eprintln!("mail (dev, not sent) to {}: {}\n{}", m.to, m.subject, m.body);
                Ok(())
            }
            Mailer::Memory(v) => {
                v.lock().unwrap().push(m);
                Ok(())
            }
            Mailer::Smtp { transport, from } => {
                use lettre::Transport;
                let msg = message(from, &m)?;
                transport.send(&msg).map(|_| ()).map_err(|e| e.to_string())
            }
        }
    }
}

/// Subject and body of the sign-in mail in the reader's language (de default, en, hu).
pub fn signin_text(lang: &str, title: &str, name: &str, code: &str, link: &str) -> (String, String) {
    match lang {
        "en" => (
            format!("Your sign-in code: {code}"),
            format!("Hi {name},\n\nyour code for {title}: {code}\n\nOr open this link:\n{link}\n\nCode and link work once and for 15 minutes.\nIf you did not ask for this, ignore this mail.\n"),
        ),
        "hu" => (
            format!("Belépési kód: {code}"),
            format!("Szia {name}!\n\nA belépési kódod ({title}): {code}\n\nVagy nyisd meg ezt a linket:\n{link}\n\nA kód és a link 15 percig, egyszer használható.\nHa nem te kérted, hagyd figyelmen kívül ezt a levelet.\n"),
        ),
        _ => (
            format!("Dein Anmeldecode: {code}"),
            format!("Hallo {name}\n\nDein Code für {title}: {code}\n\nOder öffne diesen Link:\n{link}\n\nCode und Link gelten einmal und 15 Minuten.\nFalls du das nicht angefordert hast, ignoriere diese Mail.\n"),
        ),
    }
}
