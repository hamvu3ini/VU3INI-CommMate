<p align="center"><img src="app/assets/logo_round.png" width="140" alt="VU3INI CommMate logo"></p>

<h1 align="center">VU3INI CommMate</h1>

<p align="center">Personalised WhatsApp messages and emails, one at a time, for personal use.<br>
Windows 10/11 (64-bit) desktop app by Sasanka Boruah (VU3INI)</p>

---

CommMate sends a personal message to each person on a list, one after another, through your own
WhatsApp (via WhatsApp Web, linked with a QR code) or your own email account (via your
provider's SMTP server). Every message can include the person's name and any other column from
your Excel or CSV sheet. Nothing is sent to the developer; your lists, accounts and messages
stay on your PC.

**Personal use only.** CommMate is not a marketing or bulk-messaging tool. Send only to people
who know you and have agreed to hear from you. You are responsible for their consent and for
following the rules of WhatsApp, your email provider and the law. See the
[Terms of Use](app/assets/terms.txt).

## Download

Get the latest version from the [Releases](../../releases) page:

| File | What it is |
|---|---|
| `VU3INI_CommMate_Setup_v1.0.0.exe` | Setup wizard. Installs offline, no admin rights needed, Start menu and desktop shortcuts, uninstaller. |
| `VU3INI_CommMate_Portable_v1.0.0.zip` | No-install copy. Extract and run `VU3INI-CommMate.exe`. |
| `VU3INI_CommMate_OfflineBuildKit_v1.0.0.zip` | Everything needed to build the installer yourself, with no internet and no Python. |

If Windows SmartScreen says "Windows protected your PC", click **More info**, then **Run anyway**
(the installer is not code-signed yet).

## Features

- **WhatsApp**: link once by scanning a QR code; text, emoji, any script (Assamese, Bengali,
  Hindi...), one photo, video or document per run with the message as caption.
- **Email**: CommMate talks SMTP itself (no Outlook or browser needed). Automatic or manual
  outgoing-server setup, app passwords for Gmail, Yahoo and iCloud, "Sign in with Microsoft" for
  Outlook.com and Microsoft 365, optional copy to the Sent folder over IMAP, formatted or plain
  text, common and per-recipient attachments, test email to yourself.
- **One recipient list** for both channels from Excel or CSV. Every column becomes a merge tag:
  `{Name}`, `{Var1}`, `{Var2}`, `{Room_No}`, with fallbacks like `{Name|friend}`.
- **Safe pace**: random delays, longer breaks, an hourly cap for email, pause, resume and stop,
  automatic pause when something goes wrong, CSV delivery report.
- **Master password**, auto-lock, passwords stored with Windows DPAPI, nothing sent to the
  developer.
- **Preferences** window with every option (theme, accent colour, fonts, timestamps, folders,
  pace, compute device, updates...), an (i) help icon beside every control, searchable
  illustrated help (F1), thank-you screen crediting every library's creators.
- **Compute device** for the WhatsApp browser: GPU when available with automatic fallback to the
  CPU if the GPU fails or runs out of memory.

## Build it yourself

The repository holds the source. The large offline parts (portable Python, the library wheels,
Chromium and Inno Setup) are in `VU3INI_CommMate_OfflineBuildKit_v1.0.0.zip` on the Releases
page. Extract that ZIP and run `build_installer.bat`; the README inside explains the rest. The
version number goes up by one after every successful build (`VERSION` holds the next one).

To run from source on a PC with Python 3.12:

```
python -m pip install -r app/requirements.txt
python app/main.py
```

## Tests

88 automated tests cover the recipient import, the dispatch queue, the email engine against a
real TLS mail server, the WhatsApp engine against a mock WhatsApp Web in Chromium, and the
windows driven by simulated clicks. See [vu3ini-test-report.md](vu3ini-test-report.md).

```
python -m pip install pytest aiosmtpd cryptography
python -m pytest tests
```

The tests create throw-away certificates for a local test mail server each time they run.

## Contact

Sasanka Boruah (VU3INI), Guwahati, Assam, India · hamvu3ini@gmail.com

Not affiliated with WhatsApp, Meta, Google or Microsoft. Copyright (c) 2026 Sasanka Boruah, all
rights reserved; see [LICENSE.txt](LICENSE.txt). Bundled third-party components keep their own
licences (Help > Thanks and credits in the app).
