# telegram-cron-topics

Send scheduled text and attachments through the bot that owns a private Telegram topic. Use this when a multiplexed gateway routes incoming messages to a different profile for processing.

Install on the gateway's launch profile. Tested with Hermes 1.1.1.

```sh
hermes plugins install dhvcc/hermes-plugins/telegram-cron-topics
hermes plugins enable telegram-cron-topics
```

Add the mapping under `plugins.entries` in the launch profile. Each key is a worker profile and each value names an existing gateway route. Replace the sample IDs with your private chat and topic IDs.

```yaml
gateway:
  multiplex_profiles: true
  profile_routes:
    - name: project-alerts
      platform: telegram
      bot_profile: team
      chat_id: '42'
      thread_id: '987'
      profile: project
plugins:
  entries:
    telegram-cron-topics:
      settings:
        routes:
          project: project-alerts
```

Keep the bot token on `team`. In the worker profile, set `TELEGRAM_HOME_CHANNEL` to the same chat ID and `TELEGRAM_CRON_THREAD_ID` to the same topic ID. Restart the gateway and look for `Verified cron route project-alerts via team` in the log. This startup check sends no messages.

Each mapped profile has one Telegram destination for all scheduled jobs. The plugin refuses a missing or mismatched topic, an unavailable bot, or an unauthorized route. A failed delivery cannot retry through the worker's own bot or the chat root. Unmapped profiles and other platforms keep their usual delivery behavior.

The plugin wraps internal Hermes scheduler functions while loaded. After a Hermes upgrade, check the startup log before relying on scheduled delivery.
