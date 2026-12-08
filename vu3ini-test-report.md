# vu3ini-test report: VU3INI CommMate 1.0.1 (Windows and macOS)
Date: 2026-12-08   Result: PASS WITH NOTES

## Fixed during testing
| Issue | Reference | Where | Fix |
| --- | --- | --- | --- |
| SHA-1 used to spot QR code changes | A04 / CWE-327 | whatsapp_engine.py | Switched to SHA-256 |
| XML from the online ISP database parsed without a DTD guard | CWE-20 / XXE | email_engine.py `_ispdb_lookup` | Reject any DOCTYPE/ENTITY, size cap 256 KB, fixed host |
| Silent `except: pass` in the WhatsApp engine | A10 | whatsapp_engine.py | Logged at debug level; paired-flag failure logged as a warning |
| Server that drops the connection during sign-in gave a vague message | A10 | email_engine.py `connect` | Clear "closed the connection during sign-in" message |
| Email addresses with punycode domains (e.g. Assamese IDN) rejected | CWE-20 | contacts.py | TLD pattern accepts `xn--` labels |
| Spreadsheet import blocked the window for large files | Performance | main.py `_import_file` | Reads the file in a background thread |
| Browser kept reporting "Connected" while restarting after a GPU crash | Design / A10 | whatsapp_engine.py | State goes to Loading during the restart, so no sends happen meanwhile |
| Dialog buttons, log and preview without (i) help | Usability | main.py, prefs_dialog.py, email_ui.py | Tips added; a test now checks every visible control |

| Test page (mock WhatsApp) put a file name into HTML | CWE-79 (test only) | tests/mock_wa.html | Built with DOM nodes and textContent |
| Splash screens would be a quarter smaller on macOS (72 dpi reporting) | Design | splash.py | Same 96-per-inch basis on both systems |

## Open issues
| Issue | Severity | Reference | Where | Suggested fix |
| --- | --- | --- | --- | --- |
| main.py is 1,860 lines (UI wiring for five tabs) | Low | Design: large module | app/main.py | Split the Recipients and Dispatch tabs into their own modules in a later version |
| Filling the recipients table for 100,000 rows takes about 10 s on the UI thread | Low | Performance | main.py `_reload_rec_table` | Switch the table to a model/view (QAbstractTableModel) if lists that large are used |
| WhatsApp Web automation depends on WhatsApp's page structure | Medium (external) | A10 | wa_selectors.py | Selector override file documented; ship updates when WhatsApp changes |

## Checks run
| Stage | Check | Result |
| --- | --- | --- |
| 1 | quick_scan patterns, bandit, ruff | 0 Critical, 0 High, 0 Medium after fixes |
| 1 | pip-audit on all 23 pinned packages | No known vulnerabilities |
| 2 | Secrets: SMTP password and Microsoft refresh token stored with Windows DPAPI only; never logged (redacting log filter) | Pass |
| 2 | TLS: certificate verification on for SMTP, IMAP, Microsoft, GitHub, ISPDB; password never sent unencrypted | Pass (tested with a wrong-CA server) |
| 2 | SSRF: every HTTPS call uses a fixed host allow-list; update page link limited to github.com | Pass |
| 2 | Header injection (CR/LF in names, subjects, addresses) | Pass |
| 2 | Path traversal for per-recipient attachments (`..\..\Windows\win.ini`, absolute paths) | Refused |
| 2 | CSV formula injection in reports | Neutralised |
| 2 | HTML injection: recipient values escaped in HTML email and previews | Pass |
| 2 | Resource limits: 50 MB / 100,000 rows import, attachment cap, HTTP response caps, timeouts everywhere | Pass |
| 3 | 88 automated tests: contacts, settings, queue, email engine against a real TLS SMTP server (SSL and STARTTLS), XOAUTH2, IMAP Sent copy, Microsoft device flow, UI clicks and typing, splash screens, preferences, help search, updates, auto-lock | 88 passed |
| 3 | WhatsApp engine with real Chromium and a mock WhatsApp Web: pairing, text with emoji and Assamese, photo and document with Assamese/space/& file names, invalid number, session reuse, logout | Pass |
| 3 | Compute device: GPU start failure falls back to CPU; real renderer crash (chrome://crash) restarts the browser on CPU and sending continues | Pass |
| 3 | End-to-end email run from the Dispatch tab: individual To lines, refused address marked Failed, duplicate skipped, per-recipient attachment, report auto-saved | Pass |
| 3 | Pause, Resume, Stop during an email run; wrong password pauses the run with a clear reason | Pass |
| 3 | Bad input: empty, garbage and corrupt files, wrong file type, Assamese and `&` file names, unicode addresses | Pass |
| 3 | Failure: no internet (update check, look-ups), unknown host, refused port, bad certificate, server drop mid-run | Clear messages, run pauses or reconnects |
| 3 | Performance: start-up 0.4 s, 10,000-row import 1.75 s, peak RAM 223 MB, typing stays instant | Pass |
| 3 | Offline: all libraries install from wheels\ with --no-index | Pass |
| 3 | Regression: every WhatsApp feature of the earlier app re-tested | Pass |
| 3 | 1.0.1: 88 automated tests incl. macOS Keychain storage (simulated backend) | 88 passed |
| 3 | Real Windows 11 build on the RTX 5060 PC: v1.0.0 (4.0 min) and v1.0.1 (2.9 min), offline | Pass; setup wizard opens with round logo, welcome and licence pages |
| 3 | Built Windows program --self-test on the PC: modules, assets, splash screens, bundled Chromium 158, DPAPI secret round-trip, settings | 6 of 6 passed |
| 3 | Frozen build of the macOS spec (on Linux) and --self-test | 6 of 6 passed |
| 3 | Mac requirements resolve for arm64 and x86_64, Python 3.12, macOS 14+ | 29 packages each |
| 3 | build_mac.sh (shellcheck) and GitHub workflow (actionlint) | Clean |

## Checks not run
| Check | Why | How Sasanka can run it |
| --- | --- | --- |
| Clicking through the setup wizard, Start menu shortcuts, uninstaller | Accepting the licence page needs your go-ahead | Run VU3INI_CommMate_Setup_v1.0.1.exe, start CommMate from the Start menu, uninstall from Windows Settings > Apps |
| macOS .app, Keychain, DMG, Gatekeeper "Open Anyway" | No Mac available | Run the GitHub workflow: it builds on a real Mac and runs --self-test there (fails the build if any check fails); then open the .dmg on any Mac |
| Real WhatsApp account | Only a mock WhatsApp Web page can be used in testing | Pair a spare number, send to two of your own numbers |
| Real Gmail / Zoho / Outlook accounts | No real accounts in the test environment | Set up your Gmail with an app password, Test connection, Send test email to myself |
| Microsoft sign-in against Microsoft's servers | Needs an Entra app registration (client ID) | Follow Help chapter 8.3, then Sign in with Microsoft |
| NVIDIA GPU rendering | No GPU in the test environment | Preferences > Compute device > Prefer the graphics card, pair WhatsApp, check the Connection tab says "rendering: GPU" |
| High-DPI (125 %/150 %) layout of the splash screens | Tested at 96 dpi only | Look at both splash screens on a 150 % display |

## False positives
| Finding | Why it is safe |
| --- | --- |
| CWE-94 "exec" in splash.py | Was the word exec() in a docstring (QDialog.exec); docstring reworded |
| B310/S310 urlopen | Scheme forced to https and host checked against a fixed allow-list before the call |
| S314 ElementTree | DOCTYPE/ENTITY rejected first; Python's expat has entity-expansion limits; input capped at 256 KB |
| S311 random | Used only for human-like delays between messages, not for security |
| S603 subprocess in build.py | Fixed argument lists (pip, PyInstaller, ISCC); no shell, no user text |
| S101 assert | Only in the test files |
| while True loops | Each one sleeps or blocks on an event and has a clear exit (stop flag, break, return) |
