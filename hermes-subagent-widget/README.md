# hermes-subagent-widget

Shows recent background work in a private Telegram chat. Each profile uses its own task history, and each bot and topic has a separate message. The gateway must confirm the originating profile, bot, chat and topic before an update can leave the machine.

The default text card works on Telegram for macOS. Native widgets are optional. Each private chat or topic gets one pin attempt after the first confirmed send or edit. Existing cards are reused. Timers, status changes and restarts update the same message.

Install both plugins for deadline estimates from [the supervisor](../hermes-subagent-supervisor). Requires Hermes 1.0 or newer.

```sh
hermes plugins install dhvcc/hermes-plugins/hermes-subagent-widget
hermes plugins enable hermes-subagent-widget
```

Restart the gateway. Configure each profile under `plugins.entries.hermes-subagent-widget.settings`.

| Key | Default | Purpose |
|---|---|---|
| `rows` | `6` | Maximum rows |
| `language` | `en` | English or Russian (`ru`) |
| `pin` | `true` | Pin each private chat or topic card once |
| `refresh_s` | `30` | Seconds between refreshes |
| `native_widget` | `false` | Use native widgets for new cards on supported clients |

The profile stores board IDs under `logs/subagent-widget.json`. Legacy snapshots have no reliable bot identity, so the plugin skips them. If Telegram loses a send acknowledgement or a user deletes a board, the plugin holds the slot to prevent duplicate sends. To re-enable it, stop the gateway, verify the chat and remove only the affected board entry and its matching history entry before restarting.
