# hermes-bot-skills

Unified tree of the Hermes bot skills — public, no secrets. One tree, five branches.

irc/
  hermes-irc-adapter        Customized IRC platform adapter (owner-only, single-use HMAC admin key, hot-window follow-up)
discord/
  zeppo-discord-bot         Full Discord bot setup / config / debugging (Zeppo)
  bot-unit-tests            Re-run the Zeppo Discord bot test suite after updates
  discord-bot-legal         Public Terms of Service + Privacy Policy for a Discord bot
  hermes-network-discord    Discord bot access control and voice wiring
messaging/
  hermes-messaging-setup    Connect Hermes Agent to a messaging platform (discord-centric umbrella)
voice/
  piper-voice-training      Fine-tune a custom piper/VITS TTS voice from user audio
  voice-cloning             Local open-source voice-cloning web app (Coqui)
jitsi/
  hermes-integration-sip-jitsi   Hermes <-> FreeSWITCH <-> Jigasi <-> Jitsi voice gateway
  jitsi-conference-bot      Headless AI bots that join Jitsi Meet conferences
  jitsi-operations          Operate the Jitsi server / meeting stack

Each leaf is a self-contained skill (SKILL.md + references/scripts/templates).
