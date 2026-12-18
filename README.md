# Revenant

> Deploys under the legacy name `discord-article-bot` — the Kubernetes namespace, Docker image, and all deployment identifiers are intentionally unchanged.

A Discord bot centered on AI chat in a dynamically learned channel voice, long-term and ranked memory, IRC history recall, an agentic code-execution sandbox, and image/video/music generation — with article summarization retained as a legacy capability.

For the system-level overview (software architecture, text chat and voice flows, Star Citizen knowledge + member hangar, and the Kubernetes/Cloud Run deployment topology, all with Mermaid diagrams), see [`docs/architecture.md`](docs/architecture.md). For deploy and operational details, see [`kubernetes.md`](kubernetes.md).

## Features

### Chat

- **Channel Voice**: Bot uses a dynamically learned group communication style as its voice
- **Simple Interface**: `/chat <message>` — no personality picker needed
- **TLDR**: `/tldr` sends a DM summary of what you missed while away
- **Stats**: `/stats` shows top token consumers
- **Who's Who**: The bot labels who said what in multi-user chat and knows each person's preferred name and aliases; `/whois` shows or sets them
- **Image Vision**: Attach images to chat messages for analysis and discussion
- **Channel-Scoped Memory**: Conversation history per channel
- **Reply to Continue**: Reply directly to bot messages to continue conversations
- **Conversation Limits**: 100 messages, 150k tokens, or 30 min idle timeout
- **Resume/Reset/List**: Continue expired conversations, reset them, or list resumable chats

### AI Memory (Mem0)

- **Long-Term Memory**: Bot remembers facts about users across conversations
- **Automatic Extraction**: Mem0 extracts preferences, facts, and context from conversations
- **Semantic Search**: Relevant memories are retrieved based on conversation context
- **Per-User Memories**: Each user has their own memory store
- **Shared Channel Memories**: Channel-wide facts visible to ALL users in that channel
- **3-Way Memory Search**: Parallel retrieval of personality, explicit, and shared channel memories
- **Personality-Scoped**: Memories can be filtered by personality for relevant context
- **Graceful Degradation**: Bot works normally if memory service is unavailable
- **Privacy Controls**: Users can request deletion of their memories (GDPR compliance)

### Multiplayer Chat

- **Participant Awareness**: Bot tracks who's active in each channel (30-minute window)
- **Multi-User Context**: System prompt includes list of active participants
- **@Mention Entry**: Mention the bot to start a conversation
- **Seamless Replies**: Reply to any bot message to continue conversations naturally
- **Shared Context**: All users in a channel share conversation history

### Image Generation (Nano Banana)

- **AI Image Generation**: Generate images from text prompts using Google's Gemini API
- **Reference Image Support**: Use existing images or Discord emojis as reference
- **Aspect Ratio Support**: 10 supported ratios (1:1, 16:9, 9:16, etc.)
- **Per-User Cooldowns**: Configurable cooldown to prevent abuse
- **Usage Tracking**: All generations tracked in MongoDB
- **Safety Filters**: Relies on Gemini's built-in content safety
- **Intelligent Retry**: AI analyzes failed prompts and suggests alternatives
- **Interactive Approval**: React with 1️⃣ 2️⃣ 3️⃣ to retry with suggested prompts
- **Reply to Regenerate**: Reply to a generated image with feedback to create an enhanced version

### Video Generation (Veo)

- **AI Video Generation**: Generate videos using Google's Veo 3.1
- **Text-to-Video Mode**: Generate video from text descriptions alone
- **Single Image Mode**: Animate a single image into a video (image-to-video)
- **Two Image Mode**: Provide first and last frame images for smooth transitions
- **Duration Options**: 4, 6, or 8 second videos
- **Aspect Ratios**: 16:9 (landscape) or 9:16 (portrait)
- **Discord Emoji Support**: Use Discord emojis as source images
- **Progress Updates**: Real-time status updates during generation
- **Usage Tracking**: All generations tracked in MongoDB

### Music Generation

- `/musicgen` — AI music generation (Google Lyria 3.5)
  - **Text-to-Music**: Create music from natural language descriptions
  - **Lyrics Support**: Provide structured lyrics with verse/chorus/bridge tags
  - **Visual Inspiration**: Up to 3 reference images to guide the generation style
  - **Negative Prompts**: Specify what to avoid in the generated music
  - **MP3 Output**: Multi-minute audio attachments in Discord
  - **Usage Tracking**: All generations tracked in MongoDB
- `/elevenmusic` — AI music generation (ElevenLabs `music_v1`, parallel to `/musicgen`)

### IRC History Search

- **Voice-Informed Search**: Query expansion using the group's vocabulary — searches for how the group actually talked, not just what you typed
- **Narrative Summaries**: `/recall query:"topic" summarize:true` returns a voice-styled narrative instead of raw logs
- **Semantic Search**: Vector similarity search through archived IRC conversations
- **Discord-to-IRC Mapping**: Links Discord users to their historical IRC nicknames
- **Personal History**: Filter searches to your own conversations
- **Time-Based Filtering**: Filter by year
- **Throwback Feature**: Random conversations from "this day in history"

### Voice Channel Conversation

- `/voice join` — bot joins your current voice channel; `/voice leave` — bot leaves
- **Wake Word**: Say the wake phrase (default `"hey jarvis"`) to get the bot's attention, then speak your question — it replies out loud via a Gemini Live session. Detection is keyless and fully offline (openWakeWord ONNX models run in-process)
- **Hot Follow-up Window**: After a reply, a brief window lets you keep talking without repeating the wake word
- **Voice Control Commands**: Start what you say with "that's all" / "end the conversation" (after at most a wake phrase, "please", "thanks", or "can you") to end the session once the bot's short confirmation has played, or "go quiet for ten minutes" to also ignore the wake word from everyone for that long (1–120 min, default 15); `/voice resume` ends quiet mode early
- **Dedicated Sidecar**: Runs on its own `discord-article-bot-voice` gRPC sidecar (separate from the agent sandbox sidecar), so voice sessions scale independently; it uses the `gemini-3.8-live` model in `us-central1`
- **Channel Voice Personality**: Spoken replies reuse the same learned communication-style prompt as text chat
- **Transcripts**: Every voice exchange is stored like a regular message, so it shows up in `/tldr` and memory recall

### Software factory: GitHub issues

- Ask the bot in chat to file an issue and it creates a descriptive one in this repo (labelled `bot-filed`) and replies with the link. It checks for likely duplicates first and is rate limited (defaults 3 per person and 10 in total per day, 1 per turn)
- The owner gets a Discord DM for every issue, PR or comment a factory GitHub account posts. Both halves are off by default; see `docs/agents/software-factory.md`

### Member Hangar (Star Citizen)

- Each member's ships and their component loadouts, stored in `hangar-service` (Cloud Run + Firestore) and managed with `/hangar` or the web editor
- **Web editor at https://hangar.aklabs.io**: sign in with Discord (members of the org's Discord server only), add/rename/remove ships, fit components slot by slot from only-compatible items (ranked by key stat, with the cheapest shop price), reset to stock, browse other members' hangars, import saved loadouts from spviewer.eu, and import your RSI pledge hangar from HangarXPLOR (pledge name/date, LTI). The service and editor live in the private repo `akirasoft1/sc-hangar`
- **Terminal view** (desktop): an in-game-style ship terminal layout with component images and stats, switchable with the classic table; images come from unofficial Star Citizen fansites
- **Ship wireframes**: in the Terminal view each ship is a rotatable wireframe with markers at its real hardpoint positions (switchable to the render). Wireframes are built from StarBreaker exports by a pipeline in a private repo and uploaded by admins at `/admin/models`; the extracted game data is never committed to this repo
- Ask in chat or voice: "what's a purchasable upgraded shield for my Harbinger?", "I just looted a Hemera quantum drive, is it a usable upgrade for any of my ships?", "can Micro use it?", "what's on my Connie?"
- Ship data is looked up only for questions about a member's own ships — never mentioned unprompted
- **Chat edits (text and voice)**: tell the bot what you did — "I put the Hemera in my Connie", "I just bought a Cutlass Black", "I put my Harbinger's shields back to stock" — and it records it right away and says what changed ("Connie's quantum drive: Bolon → Hemera"). Only your own hangar: the speaker is taken from Discord (the message author, or the current voice speaker), never from what's said. Asking it to update your own hangar ("mark my Connie as having a Hemera") works too; advice questions like "should I…?" never write; if a ship, item or slot is ambiguous the bot asks which

### Additional Features

- **Article Follow-up Questions**: Reply to summaries to ask follow-up questions about the article
- **RSS Feed Monitoring**: Auto-post articles from configured feeds
- **Follow-up Tracker**: Mark stories for updates
- **OpenTelemetry Tracing**: Distributed tracing for Dynatrace integration
- **OpenLLMetry (GenAI Instrumentation)**: Captures full LLM prompts, completions, and token usage in trace spans

## Prerequisites

- Node.js v22.12.0 or higher (required by `@discordjs/voice` ^0.19.0); the Docker image runs Node 24 LTS on Debian (glibc)
- Discord Bot Token ([Discord Developer Portal](https://discord.com/developers/applications))
- OpenAI API Key or Ollama instance
- MongoDB database
- Linkwarden instance (optional, for article archiving)
- Google Gemini API Key (optional, for image generation)
- Google Cloud Project with Vertex AI enabled (optional, for video generation)
- Google Cloud Storage bucket (optional, for video generation)
- Qdrant vector database (optional, for AI memory)

## Installation

1. **Clone the repository:**
   ```bash
   git clone <repository-url>
   cd discord-article-bot
   ```

2. **Install dependencies:**
   ```bash
   npm install
   ```

3. **Set up environment variables:**

   Create a `.env` file:
   ```env
   # Required
   DISCORD_TOKEN=your_discord_bot_token
   OPENAI_API_KEY=your_openai_api_key
   MONGO_URI=mongodb://localhost:27017/discord-bot

   # Optional
   OPENAI_BASE_URL=https://api.openai.com/v1
   OPENAI_MODEL=gpt-6-luna
   DEBUG=false
   ```

4. **Create system prompt file:**

   Create a `prompt.txt` file with your summarization instructions.

## Project Structure

```
discord-article-bot/
├── bot.js                        # Main bot entry point
├── tracing.js                    # OpenTelemetry configuration
├── logger.js                     # Winston logger
├── prompt.txt                    # AI system prompt
├── config/
│   └── config.js                 # Configuration management
├── commands/
│   ├── base/
│   │   └── BaseSlashCommand.js   # Base slash command class
│   └── slash/                    # All slash command implementations
│       ├── index.js              # Command exports
│       ├── ChatCommand.js        # /chat
│       ├── ChatThreadCommand.js  # /chatthread
│       ├── ChatResetCommand.js   # /chatreset (admin)
│       ├── ChatResumeCommand.js  # /chatresume
│       ├── ChatListCommand.js    # /chatlist
│       ├── CatchMeUpCommand.js   # /tldr
│       ├── StatsCommand.js       # /stats
│       ├── SummarizeCommand.js   # /summarize
│       ├── ResummarizeCommand.js # /resummarize
│       ├── ImagineCommand.js     # /imagine
│       ├── VideogenCommand.js    # /videogen
│       ├── MemoriesCommand.js    # /memories
│       ├── RememberCommand.js    # /remember
│       ├── ForgetCommand.js      # /forget
│       ├── RecallCommand.js      # /recall
│       ├── HistoryCommand.js     # /history
│       ├── ThrowbackCommand.js   # /throwback
│       ├── HelpCommand.js        # /help
│       ├── ContextCommand.js     # /context
│       └── ChannelTrackCommand.js # /channeltrack
├── handlers/
│   ├── SlashCommandHandler.js    # Slash command registry & executor
│   ├── ReactionHandler.js        # Discord reactions
│   └── ReplyHandler.js           # Reply handling for chats and summaries
├── personalities/                # Personality definitions
│   ├── index.js                  # Personality manager
│   └── channel-voice.js          # Dynamic group voice personality
├── services/
│   ├── MongoService.js            # MongoDB operations (messages, activity, stats)
│   ├── SummarizationService.js   # Article summarization logic
│   ├── ChatService.js            # Chat conversation handling
│   ├── CatchMeUpService.js       # /tldr catch-me-up synthesis
│   ├── LocalLlmService.js        # Local LLM (Ollama) integration
│   ├── Mem0Service.js            # AI memory management (Mem0 SDK)
│   ├── QdrantService.js          # IRC history vector search
│   ├── NickMappingService.js     # Discord-to-IRC nick mapping
│   ├── ChannelContextService.js  # Passive channel conversation tracking
│   ├── ImagenService.js          # Gemini image generation
│   ├── ImagePromptAnalyzerService.js # Failed image prompt analysis
│   ├── VeoService.js             # Vertex AI video generation
│   ├── LinkwardenService.js      # Linkwarden API
│   ├── LinkwardenPollingService.js
│   ├── MessageService.js         # OpenAI message handling wrapper
│   ├── MongoService.js           # Database operations
│   ├── TokenService.js           # Token counting
│   ├── CostService.js            # Cost tracking
│   └── SourceCredibilityService.js # Source rating
└── utils/
    ├── urlUtils.js
    ├── textUtils.js
    ├── tokenCounter.js           # Token counting for limits
    └── imageValidation.js        # Image type validation for vision
```

## Configuration

### Required Environment Variables

| Variable | Description |
|----------|-------------|
| `DISCORD_TOKEN` | Discord bot token |
| `OPENAI_API_KEY` | OpenAI API key |
| `MONGO_URI` | MongoDB connection string |

### Optional Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DISCORD_CLIENT_ID` | `` | Discord application client ID (for slash commands) |
| `DISCORD_TEST_GUILD_ID` | `` | Guild ID for instant command updates during development |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | API endpoint |
| `OPENAI_MODEL` | `gpt-6-luna` | Default OpenAI model (chat fallback, summaries, catch-me-up, voice profile, Mem0) |
| `OPENAI_REASONING_EFFORT` | `low` | Reasoning effort for chat calls (`none`/`low`/`medium`/`high`) |
| `BOT_ADMIN_USER_IDS` | `` | Comma-separated Discord user IDs for bot admins |
| `DEBUG` | `false` | Enable verbose logging |

### Linkwarden Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `LINKWARDEN_ENABLED` | `false` | Enable Linkwarden |
| `LINKWARDEN_URL` | `http://localhost:3000` | Linkwarden URL |
| `LINKWARDEN_API_TOKEN` | `` | API token |
| `LINKWARDEN_SOURCE_COLLECTION_ID` | `0` | Collection to monitor |
| `LINKWARDEN_DISCORD_CHANNEL_ID` | `` | Channel for posts |
| `LINKWARDEN_POLL_INTERVAL_MS` | `60000` | Poll interval |

### Mem0 (AI Memory) Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `MEM0_ENABLED` | `false` | Enable AI memory |
| `MEM0_QDRANT_HOST` | `localhost` | Qdrant vector database host |
| `MEM0_QDRANT_PORT` | `6333` | Qdrant port |
| `MEM0_COLLECTION_NAME` | `discord_memories` | Vector collection name |
| `MEM0_LLM_MODEL` | `gpt-6-luna` | Model for memory extraction |
| `MEM0_EMBEDDING_MODEL` | `text-embedding-3-small` | Embedding model |

### Qdrant IRC History Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `QDRANT_IRC_ENABLED` | `false` | Enable IRC history search |
| `QDRANT_HOST` | `localhost` | Qdrant vector database host |
| `QDRANT_PORT` | `6333` | Qdrant port |
| `QDRANT_IRC_COLLECTION` | `irc_history` | Collection name for IRC history |

**Note:** IRC history requires a pre-populated Qdrant collection with vectorized IRC logs. See `scripts/irc-parser/` for ingestion tools.

### Local LLM Configuration (Uncensored Mode)

| Variable | Default | Description |
|----------|---------|-------------|
| `LOCAL_LLM_ENABLED` | `false` | Enable local LLM integration |
| `LOCAL_LLM_BASE_URL` | `http://localhost:11434/v1` | Ollama OpenAI-compatible endpoint |
| `LOCAL_LLM_MODEL` | `dolphin-llama3:8b-v2.9-fp16` | Model to use for uncensored chat |
| `LOCAL_LLM_API_KEY` | `ollama` | API key (Ollama default is 'ollama') |
| `LOCAL_LLM_TEMPERATURE` | `0.8` | Generation temperature |
| `LOCAL_LLM_TOP_P` | `0.95` | Top-p sampling parameter |
| `LOCAL_LLM_MAX_TOKENS` | `2048` | Maximum tokens per response |
| `LOCAL_LLM_MAX_RESPONSE_LENGTH` | `500` | Max response length in characters (0 = no limit) |
| `UNCENSORED_MODE_ENABLED` | `false` | Enable uncensored mode feature |
| `UNCENSORED_ALLOWED_CHANNELS` | `` | Comma-separated channel IDs (empty = all) |
| `UNCENSORED_BLOCKED_CHANNELS` | `` | Comma-separated blocked channel IDs |
| `UNCENSORED_ALLOWED_USERS` | `` | Comma-separated user IDs (empty = all) |
| `UNCENSORED_REQUIRE_NSFW` | `false` | Only allow in NSFW channels |

**Note:** Uncensored mode requires a running Ollama instance with an uncensored model like `dolphin-llama3`. The feature routes chat requests to the local LLM when users specify `uncensored:true` in the `/chat` command.

### Image Generation Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `IMAGEGEN_ENABLED` | `false` | Enable image generation |
| `GEMINI_API_KEY` | `` | Gemini API key for image generation |
| `IMAGEGEN_MODEL` | `gemini-3.1-flash-image` | Model for image generation |
| `IMAGEGEN_ADMIN_MODEL` | `` | Premium model for admin users (falls back to standard if empty) |
| `IMAGEGEN_DEFAULT_ASPECT_RATIO` | `1:1` | Default aspect ratio |
| `IMAGEGEN_MAX_PROMPT_LENGTH` | `1000` | Maximum prompt length in characters |
| `IMAGEGEN_COOLDOWN_SECONDS` | `30` | Cooldown between generations per user |

### Veo (Video Generation) Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `VEO_ENABLED` | `false` | Enable video generation |
| `GOOGLE_CLOUD_PROJECT` | `` | Google Cloud project ID for Vertex AI |
| `GOOGLE_CLOUD_LOCATION` | `us-central1` | Google Cloud location |
| `VEO_MODEL` | `veo-3.1-fast-generate-001` | Model for video generation |
| `VEO_GCS_BUCKET` | `` | GCS bucket for storing generated videos |
| `VEO_DEFAULT_DURATION` | `8` | Default video duration in seconds (4, 6, or 8) |
| `VEO_DEFAULT_ASPECT_RATIO` | `16:9` | Default aspect ratio (16:9 or 9:16) |
| `VEO_COOLDOWN_SECONDS` | `60` | Cooldown between generations per user |

### Channel Context Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `CHANNEL_CONTEXT_ENABLED` | `false` | Enable channel context tracking |
| `CHANNEL_CONTEXT_CHANNELS` | `` | Pre-configured channel IDs (comma-separated) |
| `CHANNEL_CONTEXT_RECENT_COUNT` | `20` | Recent messages to keep in memory per channel |
| `CHANNEL_CONTEXT_BATCH_INTERVAL` | `60` | Batch indexing interval in minutes |
| `CHANNEL_CONTEXT_RETENTION_DAYS` | `30` | Retention period for indexed messages |
| `CHANNEL_CONTEXT_SEARCH_THRESHOLD` | `0.4` | Score threshold for semantic search |
| `CHANNEL_CONTEXT_EXTRACT_MEMORIES` | `false` | Enable Mem0 memory extraction from channel messages |

### Recall (v2 ranked recall) Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `RECALL_V2_ENABLED` | `false` | Route chat recall through the centralized ranked RecallService |
| `RECALL_SHADOW_ENABLED` | `false` | Compute old + new recall per turn and log both to `recall_comparisons` |
| `RECALL_SHADOW_INJECT` | `old` | Which path feeds the prompt during shadow mode (`old`/`new`) |
| `RECALL_PER_SOURCE_LIMIT` | `10` | Over-retrieval cap per source before ranking |
| `RECALL_MAX_ITEMS` | `8` | Max memories in the Memory Context block |
| `RECALL_TOKEN_BUDGET` | `600` | Token ceiling for the Memory Context block |
| `RECALL_PROMPT_MAX_TOKENS` | `4000` | Overall assembled-prompt token ceiling; memory block trimmed first if exceeded |
| `RECALL_HALF_LIFE_DAYS` | `14` | Recency decay half-life in days |
| `RECALL_ACCESS_BOOST_ALPHA` | `0.1` | Access-count boost coefficient |
| `RECALL_IMPORTANCE_SEED` | `0.5` | Seed importance for first-sight memories |
| `RECALL_IMPORTANCE_SEED_EXPLICIT` | `0.7` | Seed importance for explicit (user-authored) memories |
| `RECALL_IMPORTANCE_NUDGE` | `0.02` | Importance increment per access (capped at `RECALL_IMPORTANCE_MAX`) |
| `RECALL_IMPORTANCE_MAX` | `1.0` | Importance ceiling |
| `RECALL_QUERY_STRATEGY` | `recent-window` | `last-message` / `recent-window` / `llm-condense` |
| `RECALL_QUERY_WINDOW` | `3` | Number of recent messages used to build the recall query |
| `RECALL_W_EXPLICIT` | `1.3` | Ranking weight for `mem0:explicit` source |
| `RECALL_W_SHARED` | `1.1` | Ranking weight for `mem0:shared` source |
| `RECALL_W_CHANNEL_FACTS` | `1.0` | Ranking weight for `channel:facts` source |
| `RECALL_W_PERSONAL` | `1.0` | Ranking weight for `mem0:personal` source |
| `RECALL_W_CHANNEL_SEMANTIC` | `0.8` | Ranking weight for `channel:semantic` source |

### Voice Channel Configuration

Requires Node.js v22.12.0+ (see Prerequisites). Wake-word detection uses [openWakeWord](https://github.com/dscripka/openWakeWord) — keyless, offline, ONNX models run in-process via `onnxruntime-node` (no API key or account needed). The pretrained models are vendored under `models/openwakeword/` and baked into the bot image. Pretrained phrases: **hey jarvis** (default), **alexa**, **hey mycroft**, **hey rhasspy**. Real-time voice runs through the separate `discord-article-bot-voice` gRPC sidecar — see `k8s/voice/README.md` for deployment.

| Variable | Default | Description |
|----------|---------|-------------|
| `VOICE_ENABLED` | `false` | Enable the `/voice` command and voice channel feature |
| `VOICE_GRPC_ADDR` | `discord-article-bot-voice.discord-article-bot.svc.cluster.local:50051` | Address of the voice sidecar |
| `VOICE_WAKE_WORD` | `hey jarvis` | Wake phrase label used in messaging/logging |
| `VOICE_WAKE_MODEL` | `models/openwakeword/hey_jarvis_v0.1.onnx` | openWakeWord wake-phrase ONNX model |
| `VOICE_MEL_MODEL` | `models/openwakeword/melspectrogram.onnx` | openWakeWord mel-spectrogram ONNX model |
| `VOICE_EMBEDDING_MODEL` | `models/openwakeword/embedding_model.onnx` | openWakeWord embedding ONNX model |
| `VOICE_WAKE_THRESHOLD` | `0.5` | Detection score threshold (0–1) |
| `VOICE_LIVE_VOICE` | `Puck` | Gemini Live voice name used for spoken replies |
| `VOICE_FOLLOWUP_WINDOW_MS` | `15000` | Hot follow-up window after a reply, in ms, before the wake word is required again |
| `VOICE_IDLE_TIMEOUT_MS` | `120000` | Idle time before a voice session is torn down |
| `VOICE_MAX_SESSIONS` | `2` | Max concurrent voice sessions across the bot |
| `VOICE_MAX_SESSION_SECONDS` | `600` | Hard cap on a single voice session's length (cost guard) |
| `VOICE_SYSTEM_PROMPT` | `` | Overrides the system prompt passed to the Live session (defaults to the channel-voice personality prompt) |
| `VOICE_CONTROL_COMMANDS_ENABLED` | `true` | Enable spoken "end conversation"/"go quiet" voice control commands (phrase backstop + `Control` events); the sidecar's own `VOICE_CONTROL_TOOLS_ENABLED` must also be `true` for the model-tool detection layer |

### Agentic Sandbox Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `AGENT_WEB_SEARCH_ENABLED` | `true` | Attach ADK's native `google_search` tool to the text agent (Gemini-native models only) alongside `run_in_sandbox`, so current/external facts are answered via search instead of sandbox scraping; see `agent-sidecar/AGENTS.md` "Sandbox disposition and web search" for full details |

### Star Citizen Knowledge Configuration

Backs channel-voice text chat and voice sessions with live Star Citizen data (items, ships/vehicles, factions/missions, trade routes, commodity prices, what a location's shops sell and what's unique to it, and the org's own curated guides) via a dedicated `sc-knowledge` MCP service. Set independently on the agent sidecar (text chat) and the voice sidecar (voice sessions) — see `docs/agents/star-citizen.md` for full details.

| Variable | Default | Description |
|----------|---------|-------------|
| `SC_KNOWLEDGE_ENABLED` | `false` | Enable Star Citizen knowledge tools (set on the agent sidecar and/or the voice sidecar) |
| `SC_KNOWLEDGE_URL` | `http://sc-knowledge.discord-article-bot.svc.cluster.local:8080/mcp` | Address of the sc-knowledge MCP service |
| `UEXCORP_BEARER` | `` | Optional UEX Corp API bearer token (raises UEX rate limits); stored in Secret `sc-knowledge-secrets` |

### Software Factory (GitHub) Configuration

Set in ConfigMap `sandbox-config`; the agent sidecar reads the issue settings, the bot reads the watcher settings. Setup steps and rollout order: `docs/agents/software-factory.md`.

| Variable | Default | Description |
|----------|---------|-------------|
| `GITHUB_ISSUES_ENABLED` | `false` | Agent sidecar: attach the two issue tools |
| `GITHUB_WATCH_ENABLED` | `false` | Bot (`true`, `1` or `yes`): poll GitHub and DM the owner about factory accounts' posts |
| `GITHUB_REPO` | `akirasoft1/revenant` | The one repo, never a tool argument |
| `GITHUB_APP_ID`, `GITHUB_APP_INSTALLATION_ID` | `` | The GitHub App's IDs |
| `GITHUB_APP_PRIVATE_KEY_PATH` | `/var/secrets/github-app/private-key.pem` | Key file, from Secret `github-app-issues` |
| `GITHUB_ISSUES_PER_USER_PER_DAY` / `GITHUB_ISSUES_PER_DAY` / `GITHUB_ISSUES_PER_TURN` | `3` / `10` / `1` | Filing limits (`0` blocks; invalid values fall back to the default) |
| `GITHUB_ISSUES_GUIDES_COOLDOWN_MINUTES` | `30` | Minutes a channel can't file after its chat used the private org guides (`0` turns only this off) |
| `GITHUB_FACTORY_LOGINS` | `` | Logins whose posts are announced; Apps need the `<app-slug>[bot]` form |
| `GITHUB_NOTIFY_USER_ID` | first `BOT_ADMIN_USER_IDS` | Discord user who gets the DMs |

### Member Hangar Configuration

Set on the **bot** (for `/hangar`), on **sc-knowledge** (for the `sc_member_hangar` / `sc_member_fit_check` tools), and on the **agent** and **voice** sidecars (for chat edits: `hangar_fit` / `hangar_add_ship` / `hangar_reset`). See `docs/agents/member-hangar.md` and `docs/hangar.md`; the service itself is documented in the private repo `akirasoft1/sc-hangar`.

| Variable | Default | Description |
|----------|---------|-------------|
| `HANGAR_API_URL` | `` | hangar-service URL, also the ID-token audience — must be exactly `https://hangar.aklabs.io` (no trailing slash), the service's only accepted audience. Unset on the bot → `/hangar` is not registered; unset on sc-knowledge → the hangar tools answer "unavailable" |
| `HANGAR_SA_KEY_PATH` | `/var/secrets/hangar/key.json` | Caller credential file. Production: the Workload Identity Federation credential file (ConfigMap `hangar-wif-credentials`) that mints the ID token as `hangar-caller@`; a service-account JSON key also works |
| `HANGAR_EDITS_ENABLED` | `true` when `HANGAR_API_URL` is set | Agent + voice sidecars: chat edits of the speaker's own hangar. `false` turns them off; without `HANGAR_API_URL` they are always off. On the agent sidecar they only attach when `SC_KNOWLEDGE_ENABLED=true` |
| `HANGAR_EDITOR_URL` | `` | Bot only: web editor URL (`https://hangar.aklabs.io`). When set, `/hangar list` ends with "Edit in the browser: <url>" |

## Commands

All commands use Discord's native slash command system. Type `/` to see available commands with autocomplete.

### Summarization
| Command | Description |
|---------|-------------|
| `/summarize url:<url>` | Summarize an article |
| `/resummarize url:<url>` | Force re-summarization (bypass cache) |

### Personality Chat
| Command | Description |
|---------|-------------|
| `/chat message:<text>` | Chat with a personality (defaults to friendly) |
| `/chat message:<text> personality:<name>` | Chat with a specific personality |
| `/chat message:<text> image:<file>` | Chat about an attached image |
| `/chatthread message:<text>` | Start a dedicated chat thread |
| `/personalities` | List available personalities |
| `/chatlist` | List your resumable conversations |
| `/chatresume personality:<name> message:<text>` | Resume an expired conversation |
| `/chatreset personality:<name>` | Reset a conversation (admin only) |

### Image Generation
| Command | Description |
|---------|-------------|
| `/imagine prompt:<text>` | Generate an image from a prompt |
| `/imagine prompt:<text> ratio:<ratio>` | Generate with custom aspect ratio |
| `/imagine prompt:<text> reference:<image>` | Edit/transform a reference image |

**Supported Aspect Ratios:** 1:1, 2:3, 3:2, 3:4, 4:3, 4:5, 5:4, 9:16, 16:9, 21:9

### Video Generation
| Command | Description |
|---------|-------------|
| `/videogen prompt:<text>` | Generate a video from text (text-to-video) |
| `/videogen prompt:<text> first_frame:<image>` | Animate a single image |
| `/videogen prompt:<text> first_frame:<image> last_frame:<image>` | First and last frame transition |
| `/videogen prompt:<text> duration:<4\|6\|8>` | Set video duration |
| `/videogen prompt:<text> aspect_ratio:<16:9\|9:16>` | Set aspect ratio |

**Requirements:**
- Google Cloud service account with Vertex AI permissions
- GCS bucket for video output storage

### Memory Management
| Command | Description |
|---------|-------------|
| `/memories` | View your stored memories |
| `/remember fact:<text>` | Manually store a memory about yourself |
| `/forget` | Delete all your memories |
| `/forget search:<text>` | Delete memories matching search |

### IRC History Search
| Command | Description |
|---------|-------------|
| `/recall query:<text>` | Semantic search through IRC history |
| `/recall query:<text> my_messages:true` | Filter to your own IRC conversations |
| `/recall query:<text> year:<year>` | Filter by specific year |
| `/history` | View your own IRC history |
| `/history user:<@user>` | View a user's IRC history |
| `/throwback` | Random conversation from this day in history |

**Note:** IRC commands require Discord-to-IRC nick mapping. Commands are hidden when Qdrant service is unavailable.

### Voice
| Command | Description |
|---------|-------------|
| `/voice join` | Bot joins your current voice channel; say the wake phrase (default `"hey jarvis"`) to talk to it |
| `/voice leave` | Bot leaves the voice channel |
| `/voice resume` | Ends "go quiet" mode early (quiet mode is started by saying e.g. "go quiet for ten minutes" or "stop listening for 20 minutes"; "thanks jarvis, that's all" only ends the current conversation and does NOT start quiet mode) — reports how much quiet time was left, cancels a quiet request whose confirmation hadn't finished playing yet, or says it wasn't in quiet mode |

### Hangar (Star Citizen ships)
| Command | Description |
|---------|-------------|
| `/hangar list [member]` | List your (or another member's) ships, nicknames and what's changed from stock (plus a link to the web editor when `HANGAR_EDITOR_URL` is set) |
| `/hangar add ship:<ship> [nickname] [member]` | Add a ship (autocompletes from the catalog) |
| `/hangar rename ship:<ship> nickname:<name> [member]` | Set or change a ship's nickname |
| `/hangar remove ship:<ship> [member]` | Remove a ship |

Replies are only visible to you. Anyone can list anyone's hangar; changing another member's hangar requires a bot admin (`BOT_ADMIN_USER_IDS`). Only registered when `HANGAR_API_URL` is set — including in the environment that runs `scripts/registerCommands.js`.

### Identity

- `/whois show [member]` - see the name and aliases I use for you (or another member)
- `/whois address <name> [member]` - set the name I call you
- `/whois alias-add <alias> [member]` / `/whois alias-remove <alias> [member]` - manage other names you go by (max 10)

Anyone can edit their own entry; editing another member requires a bot admin (`BOT_ADMIN_USER_IDS`). Names need at least one letter and 2 or more characters (longer names are shortened to 24), and can't be a long run of digits; a name already used by someone else is refused. Replies are only visible to you.

To seed address names from `VOICE_SPEAKER_NAMES`: `node scripts/seed-member-identities.js` (dry run) then `--apply` (never overwrites existing entries).

### Utility
| Command | Description |
|---------|-------------|
| `/help` | Show all commands and usage |
| `/context` | View channel conversation context |
| `/channeltrack` | Manage channel tracking (admin only) |

## Adding New Personalities

Create a new file in `personalities/` with this structure:

```javascript
// personalities/my-character.js
module.exports = {
  id: 'my-character',
  name: 'Character Name',
  emoji: '🎭',
  description: 'Short description for the list',
  systemPrompt: `Full personality prompt here...`,
  exampleResponses: [
    "Example response 1",
    "Example response 2"
  ]
};
```

The personality will be automatically loaded on bot startup.

## Deployment

### Docker

```bash
docker build -t discord-article-bot .
docker run -d --env-file .env discord-article-bot
```

### Kubernetes

See [kubernetes.md](kubernetes.md) for Kubernetes deployment with Kustomize overlays.

The voice channel feature requires a second sidecar Deployment; see `k8s/voice/README.md` for its manifests, required bot-side ConfigMap/NetworkPolicy edits, and build/push/deploy steps.

## Monitoring

The bot includes OpenTelemetry tracing for Dynatrace integration:
- Traces for Linkwarden polling and article processing
- Spans for OpenAI API calls with token counts
- Auto-instrumentation for HTTP and MongoDB
- **OpenLLMetry GenAI instrumentation**: Captures full request/response content for LLM calls
  - `gen_ai.prompt.N.content` - Full prompt messages sent to the LLM
  - `gen_ai.completion.N.content` - Full completion responses
  - `gen_ai.usage.prompt_tokens` / `gen_ai.usage.completion_tokens` - Token usage
  - `gen_ai.request.model` / `gen_ai.response.model` - Model information
  - Set `TRACELOOP_TRACE_CONTENT=false` to disable content capture for privacy

### Health Check Endpoints

The bot exposes HTTP health endpoints for Kubernetes liveness and readiness probes:

| Endpoint | Purpose | Success Condition |
|----------|---------|-------------------|
| `/healthz` | Liveness probe | Process is running (always 200) |
| `/readyz` | Readiness probe | Discord client is connected (200 or 503) |

**Configuration:**

| Variable | Default | Description |
|----------|---------|-------------|
| `HEALTH_SERVER_ENABLED` | `true` | Enable/disable health server |
| `HEALTH_SERVER_PORT` | `8080` | Port for health endpoints |

**Response Format:**
```json
{
  "status": "ok",
  "discordConnected": true,
  "uptime": 3600.5
}
```

The HTTP probes are more efficient than exec probes because they don't spawn a new Node.js process for each check, avoiding the cold-start overhead that can cause timeouts.

## License

MIT License - see [LICENSE.md](LICENSE.md)
