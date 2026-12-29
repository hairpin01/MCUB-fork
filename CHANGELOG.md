# Changelog

## 2.6.8

- Added guest mode for the `.man` and `.terminal` commands through the inline bot.
- Added guest request support to the command dispatcher and inline replies.
- Added rich formatting, control buttons, and guest bot support to the terminal.
- Added the `.sec` panel to manage access to categories and individual commands.
- Improved security rule checks: owners are no longer blocked by personal deny rules, and ADMIN restrictions were clarified.
- Added a web plugin and Telegram API routes.
- Added automatic reconnection for the Telegram client and inline bot.
- Added a Telegram test backend and expanded dispatcher, security, terminal, and inline tests.
- Moved core utilities into the separate `mcub-utils` package.
- Added a module index for updates and handling for unknown module versions.
- Switched installation to prebuilt wheels and added builds for required Termux wheels.
- Raised the minimum Python version to 3.12 and removed legacy configs and unused languages.
- Telethon-MCUB: added guest mode with events, replies, context, and helper methods.
- Telethon-MCUB: added rich buttons, a rich message HTML parser, and rich media handling.
- Telethon-MCUB: added ephemeral messages, events, and ephemeral replies.
- Telethon-MCUB: added copy buttons, Layer 232 support, and rich parser fixes.
- Telethon-MCUB: fixed rich attachment handling and parsing of HTML messages ending with `&`.
